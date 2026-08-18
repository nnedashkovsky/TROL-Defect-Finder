"use strict";

/*
 * Interface logic: filters, the character probe strip, text export.
 *
 * Where the findings come from is not this file's business. It calls
 * window.Transport, which is either the local Python server or Pyodide running
 * the same Python in a Web Worker. Both hand back the identical stream of
 * events, so everything below works the same either way.
 */

const PAGE = 250;                       // how many cards we draw at a time
const KIND_ORDER = ["step", "bump", "tilt", "short"];

const state = {
  buffer: null, fileName: "",
  meta: null, glyphs: [], covered: new Set(), done: null,
  limit: PAGE, tokens: [],
};

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? "" : s)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
  .replace(/"/g, "&quot;");

/* ── Loading a file ─────────────────────────────────────────────────────── */

function stopDefault(e) { e.preventDefault(); e.stopPropagation(); }

["dragenter", "dragover"].forEach(ev => document.addEventListener(ev, e => {
  stopDefault(e); document.body.classList.add("dragging");
}));
["dragleave", "drop"].forEach(ev => document.addEventListener(ev, e => {
  stopDefault(e);
  if (ev === "drop" || e.relatedTarget === null) document.body.classList.remove("dragging");
}));
document.addEventListener("drop", e => {
  const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
  if (f) loadFile(f);
});

$("pick").addEventListener("click", () => $("file").click());
$("file").addEventListener("change", e => { if (e.target.files[0]) loadFile(e.target.files[0]); });
$("another").addEventListener("click", () => {
  $("app").hidden = true; $("drop").hidden = false; $("dropErr").textContent = "";
});

async function loadFile(file) {
  if (!/\.(otf|ttf|ttc|woff)$/i.test(file.name)) {
    $("dropErr").textContent = "Needs an .otf, .ttf, .ttc or .woff. This page cannot read .glyphs files — there is a script inside Glyphs.app for those.";
    return;
  }
  $("dropErr").textContent = "";
  state.fileName = file.name;
  state.buffer = await file.arrayBuffer();
  loadPreviewFont(state.buffer);
  analyze();
}

async function loadPreviewFont(buf) {
  document.body.classList.remove("hasfont");
  try {
    const face = new FontFace("UploadedFont", buf.slice(0));
    await face.load();
    document.fonts.add(face);
    document.body.classList.add("hasfont");
  } catch (err) {
    /* the browser rejects .ttc and some other fonts as web fonts, which is
       fine — the character previews just stay in the system font */
  }
}

/* ── Analysis ───────────────────────────────────────────────────────────── */

function currentOptions() {
  // On the first run the settings panel is not in the DOM yet, so the defaults
  // here must match what it will later show; otherwise the first run quietly
  // follows different rules.
  const boxes = document.querySelectorAll("#setChecks input[data-k]");
  const checks = boxes.length
    ? [...boxes].filter(b => b.checked).map(b => b.dataset.k)
    : ["step", "bump"];

  const sc = $("skipComposites");
  const opts = {
    checks: checks.length ? checks : ["step", "bump"],
    skipComposites: !sc || sc.checked,
  };
  document.querySelectorAll("#setNums input[data-p]").forEach(el => {
    if (el.value !== "") opts[el.dataset.p] = el.value;
  });
  return opts;
}

async function analyze() {
  $("drop").hidden = true; $("app").hidden = true; $("busy").hidden = false;
  setBusy("Reading the font…", 0);

  state.glyphs = []; state.meta = null; state.done = null; state.limit = PAGE;
  $("defsHost").querySelector("defs").textContent = "";

  let failed = null;
  try {
    if (Transport.prepare) await Transport.prepare(msg => setBusy(msg, null));
    await Transport.analyze(state.buffer, state.fileName, currentOptions(), msg => {
      if (msg.type === "error") failed = msg.message; else handle(msg);
    });
  } catch (err) {
    return fail(String(err && err.message ? err.message : err));
  }
  if (failed) return fail("Could not parse the font. " + failed);
  finish();
}

function setBusy(text, pct) {
  $("busyText").textContent = text;
  if (pct !== null) $("busyFill").style.width = pct + "%";
}

function fail(text) {
  $("busy").hidden = true; $("app").hidden = true; $("drop").hidden = false;
  $("dropErr").textContent = text;
}

function handle(msg) {
  if (msg.type === "meta") {
    state.meta = msg;
    state.covered = new Set(msg.covered || []);
    setBusy("Checking glyphs…", 0);
  } else if (msg.type === "progress") {
    const pct = msg.total ? Math.round(msg.scanned / msg.total * 100) : 0;
    setBusy(`Checked ${msg.scanned} of ${msg.total} · with findings: ${msg.hits}`, pct);
  } else if (msg.type === "glyph") {
    state.glyphs.push(msg);
  } else if (msg.type === "done") {
    state.done = msg;
  }
}

function finish() {
  $("busy").hidden = true; $("app").hidden = false;
  buildSettings(); buildHeader(); buildChips();
  const worst = state.glyphs.reduce((m, g) => Math.max(m, g.worst), 0);
  const sev = $("sev");
  sev.max = Math.max(1, Math.ceil(worst)); sev.value = 0; $("sevv").textContent = "0.0";
  renderTiles();
  refresh();
}

/* ── Header and settings ────────────────────────────────────────────────── */

function buildHeader() {
  const m = state.meta, d = state.done || {};
  $("sub").textContent =
    `${m.label} · UPM ${Math.round(m.upm)} · glyphs scanned: ${d.scanned || 0}`
    + ` · with findings: ${d.hits || 0} · findings in total: ${d.found || 0} · ${d.elapsed || 0} s`;

  const counts = kindCounts(state.glyphs);
  $("totals").innerHTML = KIND_ORDER.filter(k => m.checks.includes(k))
    .map(k => `<div class="tt"><i>${esc(m.labels[k])}</i> <b>${counts[k] || 0}</b></div>`)
    .join("");
}

function kindCounts(list) {
  const c = {};
  list.forEach(g => g.defects.forEach(d => { c[d.kind] = (c[d.kind] || 0) + 1; }));
  return c;
}

const NUM_FIELDS = [
  ["minNeighbor", "min_neighbor", "min anchor length"],
  ["minOffset", "step_min_offset", "min step offset"],
  ["maxOffset", "step_max_offset", "max step offset"],
  ["maxBump", "bump_max_height", "max excursion height"],
  ["flat", "flat_tol", "curve counts as straight up to"],
  ["collinear", "collinear_deg", "anchor tolerance, degrees"],
  ["tiltMax", "tilt_max_offset", "max deviation from axis"],
  ["shortMax", "short_max_length", "short segment threshold"],
];

let settingsBuilt = false;
function buildSettings() {
  if (settingsBuilt) return;
  settingsBuilt = true;
  const m = state.meta;

  $("setChecks").innerHTML = KIND_ORDER.map(k =>
    `<label><input type="checkbox" data-k="${k}"${m.checks.includes(k) ? " checked" : ""}>
     ${esc(m.labels[k])}</label>`).join("")
    + `<label><input type="checkbox" id="skipComposites" checked>
       skip composite glyphs</label>`;

  $("setNums").innerHTML = NUM_FIELDS.map(([q, p, title]) =>
    `<label title="${esc(title)}">${esc(title)}
     <input type="number" step="0.1" data-p="${q}" placeholder="${m.params[p]}"></label>`).join("");

  $("recalc").addEventListener("click", analyze);
  $("reset").addEventListener("click", () => {
    document.querySelectorAll("#setNums input").forEach(el => { el.value = ""; });
    analyze();
  });
}

function buildChips() {
  const m = state.meta, counts = kindCounts(state.glyphs);
  $("chips").innerHTML = KIND_ORDER.filter(k => m.checks.includes(k)).map(k =>
    `<label class="k" style="--c:${m.colors[k]}">
       <input type="checkbox" data-k="${k}" checked> ${esc(m.labels[k])}
       <b>${counts[k] || 0}</b></label>`).join(" ");
  $("chips").querySelectorAll("input").forEach(el =>
    el.addEventListener("change", () => { state.limit = PAGE; refresh(); }));
}

/* ── Character probing ──────────────────────────────────────────────────── */

function parseTokens(text) {
  const out = [], seen = new Set();
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (ch === "/") {
      let j = i + 1, name = "";
      while (j < text.length && !"/ \n\t\r".includes(text[j])) { name += text[j]; j++; }
      i = (text[j] === " ") ? j + 1 : j;
      if (name && !seen.has("n:" + name)) { seen.add("n:" + name); out.push({ name }); }
    } else if (ch === " " || ch === "\n" || ch === "\t" || ch === "\r") {
      i++;
    } else {
      const cp = text.codePointAt(i);
      const chr = String.fromCodePoint(cp);
      i += chr.length;
      if (!seen.has("c:" + cp)) { seen.add("c:" + cp); out.push({ cp, chr }); }
    }
  }
  return out;
}

function tokenState(tok) {
  const hit = state.glyphs.find(g =>
    tok.name != null ? g.name === tok.name : g.unicode === tok.cp);
  if (hit) return { cls: "bad", glyph: hit, count: hit.defects.length };
  if (tok.name != null) return { cls: "ok" };
  return { cls: state.covered.has(tok.cp) ? "ok" : "absent" };
}

function renderTiles() {
  const box = $("tiles");
  if (!state.tokens.length) {
    box.innerHTML = ""; $("probeSummary").textContent = ""; return;
  }
  let bad = 0, absent = 0;
  box.innerHTML = state.tokens.map(tok => {
    const st = tokenState(tok);
    if (st.cls === "bad") bad++;
    if (st.cls === "absent") absent++;
    const face = tok.name != null ? "" : " uploaded";
    const shown = tok.name != null ? "/" + tok.name : tok.chr;
    const sub = st.cls === "bad" ? st.count : (st.cls === "absent" ? "none" : "");
    const key = tok.name != null ? `data-name="${esc(tok.name)}"` : `data-cp="${tok.cp}"`;
    return `<div class="tile ${st.cls}${face}" ${key} title="${esc(shown)}">
      <span class="c">${esc(tok.name != null ? tok.name.slice(0, 3) : tok.chr)}</span>
      <span class="n">${esc(sub)}</span></div>`;
  }).join("");

  const parts = [`characters in the string: ${state.tokens.length}`,
                 `<b>with errors: ${bad}</b>`];
  if (absent) parts.push(`not in the font: ${absent}`);
  $("probeSummary").innerHTML = parts.join(" · ");

  box.querySelectorAll(".tile.bad").forEach(el => el.addEventListener("click", () => {
    const sel = el.dataset.name
      ? `article[data-name="${CSS.escape(el.dataset.name)}"]`
      : `article[data-cp="${el.dataset.cp}"]`;
    const card = document.querySelector(sel);
    if (card) card.scrollIntoView({ behavior: "smooth", block: "center" });
  }));
}

$("chars").addEventListener("input", e => {
  state.tokens = parseTokens(e.target.value);
  state.limit = PAGE;
  renderTiles(); refresh();
});
$("charsClear").addEventListener("click", () => {
  $("chars").value = ""; state.tokens = []; state.limit = PAGE;
  renderTiles(); refresh();
});

/* ── Filtering and rendering ────────────────────────────────────────────── */

function activeKinds() {
  const on = new Set();
  $("chips").querySelectorAll("input").forEach(el => { if (el.checked) on.add(el.dataset.k); });
  return on;
}

function filtered() {
  const kinds = activeKinds();
  const min = parseFloat($("sev").value) || 0;
  const text = $("q").value.trim().toLowerCase();

  let names = null, cps = null;
  if (state.tokens.length) {
    names = new Set(state.tokens.filter(t => t.name != null).map(t => t.name));
    cps = new Set(state.tokens.filter(t => t.cp != null).map(t => t.cp));
  }

  const out = [];
  for (const g of state.glyphs) {
    if (text && !g.name.toLowerCase().includes(text)) continue;
    if (names && !(names.has(g.name) || cps.has(g.unicode))) continue;
    const defects = g.defects.filter(d => kinds.has(d.kind) && d.weight >= min);
    if (!defects.length) continue;
    out.push({ g, defects });
  }

  const mode = $("sort").value;
  out.sort((a, b) => {
    if (mode === "name") return a.g.name.localeCompare(b.g.name);
    const aw = Math.max(...a.defects.map(d => d.weight));
    const bw = Math.max(...b.defects.map(d => d.weight));
    if (mode === "count") return b.defects.length - a.defects.length || bw - aw;
    return bw - aw;
  });
  return out;
}

function ensureDef(g) {
  if (document.getElementById(g.gid)) return;
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("id", g.gid);
  p.setAttribute("d", g.path);
  $("defsHost").querySelector("defs").appendChild(p);
}

function cardHTML(g, defects) {
  const m = state.meta;
  const counts = {};
  defects.forEach(d => { counts[d.kind] = (counts[d.kind] || 0) + 1; });
  const pills = KIND_ORDER.filter(k => counts[k]).map(k =>
    `<span class="pill" style="--c:${m.colors[k]}">${esc(m.labels[k])} ${counts[k]}</span>`).join("");

  const rows = defects.map(d => `
    <div class="d" data-kind="${d.kind}">
      ${d.lens}
      <div class="di">
        <div class="dt" style="color:${m.colors[d.kind]}">${esc(d.label)}${d.count > 1 ? " ×" + d.count : ""}</div>
        <div class="dn">${esc(d.note)}</div>
        <div class="dd">${esc(d.detail)}</div>
        <div class="dc">contour ${d.contour} · X ${d.x}  Y ${d.y}</div>
      </div>
    </div>`).join("");

  const uni = g.unicode != null ? "U+" + g.unicode.toString(16).toUpperCase().padStart(4, "0") : "—";
  const ch = g.char ? `<span class="ch">${esc(g.char)}</span>` : "";

  return `<div class="gh">${ch}<span class="gn">${esc(g.name)}</span>
      <span class="gu">${uni}</span><span class="sp"></span>${pills}</div>
    <div class="gb"><div class="ovwrap">${g.overview}</div><div class="ds">${rows}</div></div>`;
}

function refresh() {
  const rows = filtered();
  const list = $("list");
  list.innerHTML = "";

  const page = rows.slice(0, state.limit);
  const frag = document.createDocumentFragment();
  for (const { g, defects } of page) {
    ensureDef(g);
    const art = document.createElement("article");
    art.className = "g";
    art.dataset.name = g.name;
    if (g.unicode != null) art.dataset.cp = g.unicode;
    art.innerHTML = cardHTML(g, defects);
    frag.appendChild(art);
  }
  list.appendChild(frag);

  const total = rows.reduce((n, r) => n + r.defects.length, 0);
  $("shown").textContent = `${rows.length} glyphs · ${total} findings`;
  $("empty").classList.toggle("hide", rows.length > 0);

  const rest = rows.length - page.length;
  $("more").classList.toggle("hide", rest <= 0);
  if (rest > 0) $("moreBtn").textContent = `Show ${Math.min(rest, PAGE)} more of ${rest}`;

  if (!$("exportPanel").hidden) buildExport(rows);
}

$("moreBtn").addEventListener("click", () => { state.limit += PAGE; refresh(); });
$("q").addEventListener("input", () => { state.limit = PAGE; refresh(); });
$("sort").addEventListener("change", refresh);
$("sev").addEventListener("input", () => {
  $("sevv").textContent = parseFloat($("sev").value).toFixed(1);
  state.limit = PAGE; refresh();
});

/* ── Text export ────────────────────────────────────────────────────────── */

$("toggleExport").addEventListener("click", () => {
  const panel = $("exportPanel");
  panel.hidden = !panel.hidden;
  if (!panel.hidden) buildExport(filtered());
});
$("exportFmt").addEventListener("change", () => buildExport(filtered()));

function buildExport(rows) {
  const fmt = $("exportFmt").value;
  let text = "";

  if (fmt === "chars") {
    text = rows.map(r => r.g.char).filter(Boolean).join("");
  } else if (fmt === "glyphs") {
    text = rows.map(r => "/" + r.g.name).join("");
  } else if (fmt === "names") {
    text = rows.map(r => r.g.name).join(" ");
  } else if (fmt === "lines") {
    text = rows.map(r => {
      const worst = r.defects.reduce((a, b) => (b.weight > a.weight ? b : a));
      return [r.g.name, r.g.char || "", worst.label, worst.value.toFixed(2),
              r.defects.length > 1 ? "(+" + (r.defects.length - 1) + ")" : ""]
        .filter(Boolean).join("\t");
    }).join("\n");
  } else {
    const m = state.meta, d = state.done || {};
    const head = [
      `Contour Defect Finder — ${m.label}`,
      `UPM ${Math.round(m.upm)} · checks: ${m.checks.join(", ")}`,
      `scanned ${d.scanned || 0}, with findings ${rows.length},`
        + ` findings in total ${rows.reduce((n, r) => n + r.defects.length, 0)}`,
      "",
    ];
    const body = rows.map(r => {
      const uni = r.g.unicode != null
        ? "U+" + r.g.unicode.toString(16).toUpperCase().padStart(4, "0") : "—";
      const lines = r.defects.map(x =>
        `    ${x.label}${x.count > 1 ? " ×" + x.count : ""} — ${x.note}`
        + `  [contour ${x.contour}, X ${x.x} Y ${x.y}]`);
      return [`${r.g.name}  ${r.g.char || ""}  ${uni}`].concat(lines).join("\n");
    });
    text = head.concat(body).join("\n");
  }

  $("exportBox").value = text;
}

$("copy").addEventListener("click", async () => {
  const box = $("exportBox");
  try {
    await navigator.clipboard.writeText(box.value);
  } catch (e) {
    box.removeAttribute("readonly"); box.select();
    document.execCommand("copy"); box.setAttribute("readonly", "");
  }
  const btn = $("copy");
  btn.textContent = "Copied"; btn.classList.add("copied");
  setTimeout(() => { btn.textContent = "Copy"; btn.classList.remove("copied"); }, 1400);
});

$("download").addEventListener("click", () => {
  const blob = new Blob([$("exportBox").value], { type: "text/plain;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = (state.fileName.replace(/\.[^.]+$/, "") || "font") + "-defects.txt";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
});
