/* IPTVPi bediening (pc en telefoon): bladeren, afspelen op een of alle tv's, elke tv apart bedienen en instellen. */
"use strict";
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const PAGE = 120;
const FAV = "__fav";
const S = { country: "", kind: "movie", cat: null, q: "", items: [], offset: 0, done: false, loading: false, cats: [], tvs: [], targets: ["pi"], update: null, updKey: "" };

async function api(path, body) {
  const opt = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json", "X-IPTV-Remote": "1" }, body: JSON.stringify(body),
  };
  const r = await fetch(path, opt);
  const data = await r.json().catch(() => ({}));
  if (r.status === 401) { showPair(); throw new Error("Niet gekoppeld"); }
  if (!r.ok) throw new Error(data.error || `Fout ${r.status}`);
  return data;
}

let toastTimer;
function toast(msg, ms = 2500) {
  const t = $("#toast");
  t.textContent = msg; t.classList.remove("hidden");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.add("hidden"), ms);
}
const mmss = (s) => { s = Math.floor(s || 0); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, x = s % 60; return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(x).padStart(2, "0"); };

/* ---------- koppelen ---------- */
function showPair() { $("#app").classList.add("hidden"); $("#pair").classList.remove("hidden"); $("#pairkey").focus(); }
$("#pairform").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("#pairerr").textContent = "";
  try {
    await api("/api/remote/login", { key: $("#pairkey").value.trim() });
    if (new URLSearchParams(location.search).get("next") === "tv") { location.href = "/tv"; return; }
    start();
  } catch (e) { $("#pairerr").textContent = e.message; }
});

/* ---------- lijsten ---------- */
async function loadCats() {
  $("#cats").innerHTML = "";
  S.cats = S.kind === "favorites" ? [] : await api(`/api/categories?kind=${S.kind === "guide" ? "live" : S.kind}`).catch(() => []);
  buildFilters();
  renderCats();
}

/* Het land komt uit de categorienamen ("NL | Films", "|EN| Comedy") */
function buildFilters() {
  const withCountry = S.cats.filter((c) => c.country);
  const show = withCountry.length >= 2;
  $("#filters").classList.toggle("hidden", !show);
  if (!show) { S.country = ""; return; }
  const counts = {};
  for (const c of S.cats) {
    const k = c.country || "_";
    counts[k] = counts[k] || { name: c.country_name || "Overig / onbekend" };
  }
  const rank = (k) => (k === "NL" ? -2 : k === "BE" ? -1 : k === "_" ? 99 : 0);
  const order = Object.entries(counts).sort((a, b) => rank(a[0]) - rank(b[0]) || a[1].name.localeCompare(b[1].name, "nl"));
  if (S.country && !counts[S.country]) S.country = "";
  $("#fcountry").innerHTML = `<option value="">Alle landen</option>` +
    order.map(([k, v]) => `<option value="${esc(k)}" ${S.country === k ? "selected" : ""}>${esc(v.name)}</option>`).join("");
}

const inCountry = (c) => !S.country || (S.country === "_" ? !c.country : c.country === S.country);
const inFilter = inCountry;

function renderCats() {
  const list = S.cats.filter(inFilter);
  if (S.cat && S.cat !== FAV && !list.some((c) => c.id === S.cat)) S.cat = null;
  const all = (S.kind === "guide" ? `<div class="cat ${S.cat === FAV ? "on" : ""}" data-id="${FAV}"><span>★ Favorieten</span><span></span></div>` : "") +
    `<div class="cat ${S.cat ? "" : "on"}" data-id=""><span>Alles${S.country ? " (filter)" : ""}</span><span></span></div>`;
  const multi = new Set(S.cats.map((c) => c.source_id)).size > 1;
  $("#cats").innerHTML = all + list.map((c) =>
    `<div class="cat ${S.cat === c.id ? "on" : ""}" data-id="${esc(c.id)}"><span>${esc(c.name)}${multi ? ` <small class="muted">· ${esc(c.source_name || c.source_id)}</small>` : ""}</span><span>${c.loaded ? c.count : ""}</span></div>`).join("");
}

$("#fcountry").addEventListener("change", (e) => { S.country = e.target.value; S.cat = null; renderCats(); loadItems(true); });

async function loadItems(reset) {
  if (S.kind === "guide") return loadGrid(reset);
  if (S.loading || (!reset && S.done)) return;
  if (reset) { S.items = []; S.offset = 0; S.done = false; $("#grid").innerHTML = ""; }
  S.loading = true; $("#more").textContent = "Laden…";
  const p = new URLSearchParams({ kind: S.kind, offset: S.offset, limit: PAGE });
  if (S.cat) p.set("category", S.cat);
  else if (S.country && S.kind !== "favorites") {
    const ids = S.cats.filter(inFilter).map((c) => c.id);
    if (!ids.length) { S.loading = false; $("#more").textContent = "Niets gevonden."; return; }
    p.set("categories", ids.join(","));
  }
  if (S.q) p.set("q", S.q);
  try {
    const rows = await api(`/api/items?${p}`);
    S.items.push(...rows); S.offset += rows.length; S.done = rows.length < PAGE;
    render(rows);
    $("#more").textContent = S.items.length ? (S.done ? "" : "Scroll voor meer…") : "Niets gevonden.";
    $("#count").textContent = S.items.length ? `${S.items.length}${S.done ? "" : "+"} titels` : "";
  } catch (e) { $("#more").textContent = e.message; }
  S.loading = false;
}

function render(rows) {
  $("#grid").classList.toggle("list", S.kind === "live");
  const start = S.items.length - rows.length;
  $("#grid").insertAdjacentHTML("beforeend", rows.map((it, i) => {
    const idx = start + i;
    if (it.kind === "live") {
      const now = it.now ? `<div class="muted">${esc(it.now.title || "")}</div>` : "";
      return `<div class="card ch" data-i="${idx}">${it.number ? `<span class="num">${it.number}</span>` : ""}
        ${it.logo ? `<img src="${esc(it.logo)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.style.visibility='hidden'">` : `<div class="logo"></div>`}
        <div class="info"><div class="chname">${it.fav ? '<span class="fav">★</span> ' : ""}<span>${esc(it.name)}</span>${it.now ? `<button class="gidsbtn arcbtn" title="Tv-gids van deze zender (automatisch overschakelen)">📅</button>` : ""}${it.extra?.archive ? `<button class="arcbtn" title="Terugkijken (${it.extra.archive} ${it.extra.archive === 1 ? "dag" : "dagen"})">🕘</button>` : ""}</div>${now}</div>
        <button class="pcbtn" title="Afspelen op deze pc (VLC)">💻</button></div>`;
    }
    const img = it.logo ? `style="background-image:url('${esc(it.logo).replace(/'/g, "%27")}')"` : "";
    return `<div class="card" data-i="${idx}"><div class="poster" ${img}>${it.logo ? "" : it.kind === "series" ? "▤" : "🎬"}</div>
      <div class="t" title="${esc(it.name)}">${it.fav ? '<span class="fav">★</span> ' : ""}${esc(it.name)}</div></div>`;
  }).join(""));
}

/* ---------- tv's ---------- */
// In de Windows-app: deze pc is zelf ook een tv (speelt af met mpv)
const DESKTOP = window.IPTVDesktop || null;
const tvLabel = (t) => t.name + (DESKTOP && t.id === DESKTOP.id ? " (deze pc)" : "");
const tvById = (id) => S.tvs.find((t) => t.id === id);
// Afspelen op: een of meer tv's tegelijk (knoppen die je aan/uit zet)
function targetName() {
  const names = S.targets.map((id) => { const t = tvById(id); return t ? tvLabel(t) : DESKTOP && id === DESKTOP.id ? "deze pc" : null; }).filter(Boolean);
  if (!names.length) return "geen tv gekozen";
  return names.length > 2 ? `${names.length} tv's` : names.join(" + ");
}
function saveTargets() {
  try { localStorage.setItem("targets", JSON.stringify(S.targets)); } catch { /* geen opslag */ }
}
function toggleTarget(id) {
  if (S.targets.includes(id)) {
    if (S.targets.length > 1) S.targets = S.targets.filter((x) => x !== id);   // minstens één blijft aan
  } else S.targets = [...S.targets, id];
  saveTargets(); renderTargets();
}
function setTarget(id) { S.targets = [id]; saveTargets(); renderTargets(); }
function chipsHtml() {
  return S.tvs.map((t) => `<button type="button" class="chip ${S.targets.includes(t.id) ? "on" : ""} ${t.online ? "" : "off"}" data-target="${esc(t.id)}" title="${t.online ? "Aan/uit zetten om hierop af te spelen" : "Staat uit of de app is niet open"}">
      <span class="ck">${S.targets.includes(t.id) ? "✓" : ""}</span>${esc(tvLabel(t))}</button>`).join("") +
    (S.tvs.filter((t) => t.online).length > 2 ? `<button type="button" class="chip all" data-target="*">Alle</button>` : "");
}
function renderTargets() {
  // tv's die niet (meer) bestaan weghalen; de pc zelf meldt zich soms net na het laden: die laten staan
  if (S.tvs.length) {
    S.targets = S.targets.filter((id) => tvById(id) || (DESKTOP && id === DESKTOP.id));
    if (!S.targets.length) S.targets = [S.tvs[0].id];
  }
  const html = chipsHtml();
  document.querySelectorAll(".tchips").forEach((el) => { if (el.dataset.html !== html) { el.innerHTML = html; el.dataset.html = html; } });
  document.querySelectorAll(".tname").forEach((el) => { el.textContent = targetName(); });
}
document.addEventListener("click", (e) => {
  const c = e.target.closest(".chip[data-target]"); if (!c) return;
  e.preventDefault(); e.stopPropagation();
  if (c.dataset.target === "*") { S.targets = S.tvs.filter((t) => t.online).map((t) => t.id); saveTargets(); renderTargets(); }
  else toggleTarget(c.dataset.target);
}, true);

/* ---------- detail ---------- */
function openModal(html) { $("#mbox").innerHTML = `<button class="close" title="Sluiten">✕</button>` + html; $("#modal").classList.remove("hidden"); renderTargets(); }
function closeModal() { $("#modal").classList.add("hidden"); $("#mbox").innerHTML = ""; $("#mbox").style.backgroundImage = ""; }
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal" || e.target.classList.contains("close")) closeModal(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });

async function play(item, episode, resume = true) {
  const label = `${item.name}${episode ? " – " + (episode.name || "") : ""}`;
  toast(`Starten op ${targetName()}: ${label}`);
  try {
    const r = await api("/api/tvs/play", { targets: S.targets, item_id: item.id, episode: episode || null, resume });
    closeModal();
    toast(`▶ ${label} — op ${r.started.join(", ")}${r.problems.length ? ` (niet op: ${r.problems.join("; ")})` : ""}`, r.problems.length ? 6000 : 3000);
    setTimeout(pollTvs, 800);
  } catch (e) { toast(`Afspelen mislukt: ${e.message}`, 6000); }
}

/* ---------- terugkijken ---------- */
const hhmm = (t) => new Date(t * 1000).toLocaleTimeString("nl-NL", { hour: "2-digit", minute: "2-digit" });
function dayLabel(t) {
  const d = new Date(t * 1000), today = new Date();
  const diff = Math.round((new Date(today.toDateString()) - new Date(d.toDateString())) / 86400000);
  if (diff === 0) return "Vandaag";
  if (diff === 1) return "Gisteren";
  if (diff === -1) return "Morgen";
  return d.toLocaleDateString("nl-NL", { weekday: "short", day: "numeric", month: "short" });
}

async function playArchive(item, prog, resume = true, targets = S.targets) {
  const label = `${item.name}: ${prog.title}`;
  toast(`Starten: ${label}`);
  try {
    const r = await api("/api/tvs/play", { targets, item_id: item.id, archive: prog, resume });
    closeModal();
    toast(`▶ ${label} — op ${r.started.join(", ")}${r.problems.length ? ` (niet op: ${r.problems.join("; ")})` : ""}`, 4000);
    setTimeout(pollTvs, 800);
  } catch (e) { toast(`Afspelen mislukt: ${e.message}`, 6000); }
}

async function openArchive(item, dayIdx) {
  openModal(`<div style="flex:1;min-width:0"><h2>🕘 ${esc(item.name)}</h2><div class="muted">Gids laden…</div></div>`);
  let data;
  try { data = await api(`/api/archive?id=${encodeURIComponent(item.id)}`); }
  catch (e) { openModal(`<div><h2>🕘 ${esc(item.name)}</h2><div class="err">${esc(e.message)}</div></div>`); return; }
  const progs = data.programs || [];
  if (!progs.length) { openModal(`<div><h2>🕘 ${esc(item.name)}</h2><p class="muted">Er zijn (nog) geen programma's om terug te kijken.</p></div>`); return; }
  const days = [...new Set(progs.map((p) => dayLabel(p.start)))];
  const show = (di) => {
    const day = days[di];
    const list = progs.filter((p) => dayLabel(p.start) === day);
    openModal(`${item.logo ? `<img class="big chlogo" src="${esc(item.logo)}" alt="" referrerpolicy="no-referrer" onerror="this.remove()">` : ""}
      <div style="flex:1;min-width:0"><h2>🕘 ${esc(item.name)} terugkijken</h2>
      <div class="muted">${data.days} ${data.days === 1 ? "dag" : "dagen"} terug te kijken</div>
      <div class="seasons">${days.map((d, i) => `<button data-d="${i}" class="${i === di ? "on" : ""}">${esc(d)}</button>`).join("")}</div>
      <div class="acts">Afspelen ${targetPicker()}</div>
      <div class="arclist">${list.map((p) => `<div class="ep arc ${p.now ? "now" : ""}" data-p="${progs.indexOf(p)}">
          <span class="n">${hhmm(p.start)}</span>
          <span class="arct"><b>${esc(p.title)}</b>${p.descr ? `<small>${esc(p.descr)}</small>` : ""}</span>
          <span class="d">${p.now ? '<span class="badge live">nu</span>' : p.resume > 60 ? `verder op ${mmss(p.resume)}` : `${Math.round((p.stop - p.start) / 60)} min`}</span>
          <span class="epplay">${p.now ? "⟲" : "▶"}</span></div>`).join("")}</div></div>`);
    $("#mbox").querySelectorAll("[data-d]").forEach((b) => b.addEventListener("click", () => show(+b.dataset.d)));
    $("#mbox").querySelectorAll("[data-p]").forEach((r) => r.addEventListener("click", () => {
      const p = progs[+r.dataset.p];
      playArchive(item, p, !p.now);
    }));
    const last = $("#mbox .arclist .ep:last-child"); if (last && di === days.length - 1) last.scrollIntoView({ block: "nearest" });
  };
  show(dayIdx ?? days.length - 1);
}

/* ---------- live: vanaf begin of live ---------- */
async function playFromStart(item, targets = S.targets) {
  try {
    const d = await api(`/api/archive?id=${encodeURIComponent(item.id)}`);
    const cur = (d.programs || []).find((p) => p.now);
    if (!cur) { toast("Dit programma is niet vanaf het begin te kijken; live gestart"); play(item); return; }
    playArchive(item, cur, false, targets);
  } catch (e) { toast(e.message, 5000); }
}
function openLiveChoice(item) {
  const n = item.now;
  const mins = Math.round((Date.now() / 1000 - n.start) / 60);
  openModal(`<div style="flex:1;min-width:0"><h2>${esc(item.name)}</h2>
    <p><b>${esc(n.title || "")}</b><br><span class="muted">begon om ${hhmm(n.start)} · ${mins} min geleden</span></p>
    <div class="acts"><button class="play" id="lc-live">▶ Live kijken</button><button id="lc-start">⟲ Vanaf het begin</button>${targetPicker()}</div></div>`);
  $("#lc-live").addEventListener("click", () => play(item));
  $("#lc-start").addEventListener("click", () => { closeModal(); playFromStart(item); });
}

/* ---------- tv-gids per zender + automatisch overschakelen ---------- */
S.schedules = [];
S.schedLog = [];
async function loadSchedules() {
  try {
    S.schedules = await api("/api/schedules");
    S.schedLog = await api("/api/schedules/log").catch(() => []);
    if (S.kind === "now") renderNow();
  } catch { /* oude Pi */ }
}
const isPlanned = (itemId, start) => S.schedules.find((x) => x.item_id === itemId && x.start === start);

async function openGuide(item) {
  openModal(`<div style="flex:1;min-width:0"><h2>📅 ${esc(item.name)}</h2><div class="muted">Gids laden…</div></div>`);
  let rows = [];
  try { rows = await api(`/api/epg?id=${encodeURIComponent(item.id)}&limit=60`); } catch (e) { toast(e.message); }
  await loadSchedules();
  const nowT = Date.now() / 1000;
  const days = [...new Set(rows.map((p) => dayLabel(p.start)))];
  const show = (di) => {
    const list = rows.filter((p) => dayLabel(p.start) === days[di]);
    openModal(`${item.logo ? `<img class="big chlogo" src="${esc(item.logo)}" alt="" referrerpolicy="no-referrer" onerror="this.remove()">` : ""}
      <div style="flex:1;min-width:0"><h2>📅 ${esc(item.name)}</h2>
      <div class="muted">Klik op een programma dat nog komt: als het begint, schakelen de gekozen tv's automatisch over (wat er dan speelt stopt).</div>
      <div class="seasons">${days.map((d, i) => `<button data-d="${i}" class="${i === di ? "on" : ""}">${esc(d)}</button>`).join("")}
        ${item.extra?.archive ? `<button id="g-arc">🕘 Terugkijken</button>` : ""}</div>
      <div class="acts">Overschakelen ${targetPicker()}</div>
      <div class="arclist">${list.map((p) => {
        const running = p.start <= nowT && nowT < p.stop;
        const planned = isPlanned(item.id, p.start);
        return `<div class="ep arc ${running ? "now" : ""}" data-p="${rows.indexOf(p)}">
          <span class="n">${hhmm(p.start)}</span>
          <span class="arct"><b>${esc(p.title || "")}</b>${p.descr ? `<small>${esc(p.descr)}</small>` : ""}</span>
          <span class="d">${running ? `<button class="play gl-live">▶ Live</button>${item.extra?.archive ? '<button class="gl-start">⟲ Begin</button>' : ""}`
            : planned ? `<span class="badge plan">⏰ gepland</span>` : '<span class="muted">⏰ plannen</span>'}</span></div>`;
      }).join("") || '<p class="muted">Geen gidsgegevens voor deze zender.</p>'}</div></div>`);
    $("#mbox").querySelectorAll("[data-d]").forEach((b) => b.addEventListener("click", () => show(+b.dataset.d)));
    $("#g-arc")?.addEventListener("click", () => openArchive(item));
    $("#mbox").querySelectorAll("[data-p]").forEach((r) => r.addEventListener("click", async (ev) => {
      const p = rows[+r.dataset.p];
      if (ev.target.closest(".gl-live")) { play(item); return; }
      if (ev.target.closest(".gl-start")) { closeModal(); playFromStart(item); return; }
      if (p.start <= Date.now() / 1000) return;
      const planned = isPlanned(item.id, p.start);
      try {
        if (planned) {
          await api("/api/schedules/delete", { id: planned.id });
          toast(`Gepland overschakelen geannuleerd: ${p.title}`);
        } else {
          await api("/api/schedules", { item_id: item.id, start: p.start, stop: p.stop, title: p.title, targets: S.targets });
          toast(`⏰ Om ${hhmm(p.start)} schakelt ${targetName()} naar ${item.name} (${p.title})`, 6000);
        }
        await loadSchedules(); show(di);
      } catch (e) { toast(e.message, 5000); }
    }));
  };
  if (!days.length) { openModal(`<div><h2>📅 ${esc(item.name)}</h2><p class="muted">Geen gidsgegevens voor deze zender.</p></div>`); return; }
  show(0);
}

function schedulesHtml() {
  const recent = (S.schedLog || []).filter((h) => Date.now() / 1000 - h.time < 24 * 3600);
  if (!S.schedules.length && !recent.length) return "";
  const name = (id) => tvById(id)?.name || id;
  const logHtml = recent.map((h) => {
    const res = Object.entries(h.results || {});
    const ok = res.length && res.every(([, v]) => v === "ok");
    return `<div class="ep arc"><span class="n">${hhmm(h.start)}</span>
      <span class="arct"><b>${ok ? "✓" : "⚠"} ${esc(h.title || "")}</b><small>${esc(h.channel)} · ${res.map(([tv, v]) => esc(tv) + ": " + (v === "ok" ? "overgeschakeld" : esc(v))).join(" · ") || "geen tv"}</small></span></div>`;
  }).join("");
  return `<section class="tvcard"><div class="tvhead"><b>⏰ Gepland overschakelen</b></div>
    ${S.schedules.length ? "" : '<p class="muted">Niets gepland. Plannen doe je in de 📅 Tv-gids.</p>'}
    ${S.schedules.map((x) => `<div class="ep arc"><span class="n">${hhmm(x.start)}</span>
      <span class="arct"><b>${esc(x.title || "")}</b><small>${esc(x.channel)} · ${esc(dayLabel(x.start))} · op ${esc(x.targets.map(name).join(", "))}</small></span>
      <button class="sch-del" data-sid="${esc(x.id)}" title="Annuleren">✕</button></div>`).join("")}
    ${logHtml ? `<div class="muted" style="margin-top:10px">Afgelopen 24 uur</div>${logHtml}` : ""}</section>`;
}

const targetPicker = () => `<div class="tpick"><span>op</span><div class="tchips"></div></div>`;

/* Afspelen op deze pc: de Pi geeft het stream-adres, Windows opent het lijstje in VLC */
async function pcPlay(item, episode) {
  try {
    const r = await api("/api/pcstream", { item_id: item.id, episode: episode || null });
    const lines = ["#EXTM3U", `#EXTINF:-1,${r.title}`];
    if (r.user_agent) lines.push(`#EXTVLCOPT:http-user-agent=${r.user_agent}`);
    const ref = r.headers && (r.headers.Referer || r.headers.referer);
    if (ref) lines.push(`#EXTVLCOPT:http-referrer=${ref}`);
    lines.push(r.url, "");
    const blob = new Blob([lines.join("\r\n")], { type: "audio/x-mpegurl" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = (r.title || "film").replace(/[^\w\- ]+/g, "").trim().slice(0, 60) + ".m3u";
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
    let first = false;
    try { first = !localStorage.getItem("pcplay-hint"); localStorage.setItem("pcplay-hint", "1"); } catch { /* geen opslag */ }
    toast(first
      ? "Open het gedownloade bestand met VLC. Tip: klik in Edge bij de download op ⋯ → 'Altijd bestanden van dit type openen'."
      : `Openen in VLC: ${r.title}`, first ? 9000 : 3000);
  } catch (e) { toast(`Afspelen op pc mislukt: ${e.message}`, 5000); }
}

async function toggleFav(item) {
  const r = await api("/api/favorite", { item_id: item.id });
  item.fav = r.fav;
  toast(r.fav ? "★ Toegevoegd aan favorieten" : "Verwijderd uit favorieten");
}

function detailHtml(d) {
  const meta = [d.year, d.rating ? `★ ${d.rating}` : "", d.duration, d.genre].filter(Boolean).map(esc).join(" · ");
  return `<div class="meta">${meta}</div>
    <p>${d.plot ? esc(d.plot) : '<span class="muted">Geen omschrijving beschikbaar.</span>'}</p>
    ${d.director ? `<div class="credit"><span>Regie</span>${esc(d.director)}</div>` : ""}
    ${d.cast ? `<div class="credit"><span>Met</span>${esc(d.cast)}</div>` : ""}
    ${d.country ? `<div class="credit"><span>Land</span>${esc(d.country)}</div>` : ""}`;
}
function backdrop(d) {
  $("#mbox").style.backgroundImage = d && d.backdrop
    ? `linear-gradient(90deg, rgba(23,26,33,.97) 40%, rgba(23,26,33,.82)), url("${encodeURI(d.backdrop)}")` : "";
}

/* Downloaden: via de Pi, met een nette bestandsnaam */
function dlUrl(item, ep) {
  let u = `/download?id=${encodeURIComponent(item.id)}`;
  if (ep) u += `&episode=${encodeURIComponent(JSON.stringify({ id: ep.id, name: ep.name, ext: ep.ext, num: ep.num }))}`;
  return u;
}
document.addEventListener("click", (e) => { if (e.target.closest("#m-dl")) toast("Download gestart — het bestand verschijnt in je downloads", 5000); });

async function openMovie(item) {
  openModal(`<div><h2>${esc(item.name)}</h2><div class="muted">Gegevens laden…</div></div>`);
  const info = await api(`/api/item?id=${encodeURIComponent(item.id)}`).catch(() => item);
  const d = info.details || info.extra || {};
  const poster = d.poster || info.logo;
  openModal(`${poster ? `<img class="big" src="${esc(poster)}" alt="" referrerpolicy="no-referrer" onerror="this.remove()">` : ""}
    <div><h2>${esc(info.name)}</h2>${detailHtml(d)}
    <div class="acts">
      ${info.resume > 60 ? `<button class="play" id="m-resume">▶ Verder kijken (${mmss(info.resume)})</button><button id="m-start">⟲ Vanaf het begin</button>`
                         : `<button class="play" id="m-start">▶ Afspelen</button>`}
      ${targetPicker()}
    </div>
    <div class="acts">
      <a class="btn" id="m-dl" href="${dlUrl(item)}" download title="Film downloaden naar dit apparaat">⬇ Downloaden</a>
      <button id="m-pc" class="pconly">💻 Afspelen op pc</button>
      <button id="m-fav">${item.fav ? "★ Uit favorieten" : "☆ Favoriet"}</button>
    </div></div>`);
  backdrop(d);
  $("#m-resume")?.addEventListener("click", () => play(item, null, true));
  $("#m-start").addEventListener("click", () => play(item, null, false));
  $("#m-pc").addEventListener("click", () => pcPlay(item));
  $("#m-fav").addEventListener("click", () => toggleFav(item).then(closeModal));
}

async function openSeries(item) {
  openModal(`<div><h2>${esc(item.name)}</h2><div class="muted">Afleveringen laden…</div></div>`);
  let info;
  let det = {};
  try {
    [info, det] = await Promise.all([api(`/api/series?id=${encodeURIComponent(item.id)}`),
      api(`/api/item?id=${encodeURIComponent(item.id)}`).catch(() => ({}))]);
  }
  catch (e) { openModal(`<div><h2>${esc(item.name)}</h2><div class="err">${esc(e.message)}</div></div>`); return; }
  if (!info.seasons?.length) { openModal(`<div><h2>${esc(item.name)}</h2><div class="muted">Geen afleveringen gevonden.</div></div>`); return; }
  const d = Object.assign({}, det.details || {}, Object.fromEntries(
    ["plot", "rating", "year", "genre", "duration", "director", "cast", "backdrop"].filter((k) => info[k]).map((k) => [k, info[k]])));
  const show = (si) => {
    const season = info.seasons[si];
    openModal(`${info.logo ? `<img class="big" src="${esc(info.logo)}" alt="" referrerpolicy="no-referrer">` : ""}
      <div style="flex:1;min-width:0"><h2>${esc(info.name)}</h2>${detailHtml(d)}
      <div class="seasons">${info.seasons.map((s, i) => `<button data-s="${i}" class="${i === si ? "on" : ""}">${esc(s.name)}</button>`).join("")}
        <button id="m-fav">${item.fav ? "★ Uit favorieten" : "☆ Favoriet"}</button></div>
      <div class="acts">Afspelen ${targetPicker()}</div>
      <div>${season.episodes.map((e, i) => `<div class="ep" data-e="${i}"><span class="n">${esc(e.num ?? "")}</span><span>${esc(e.name)}</span><span class="d">${esc(e.duration || "")}</span><a class="dlbtn" href="${dlUrl(item, e)}" download title="Aflevering downloaden">⬇</a><button class="pcbtn" data-pc="${i}" title="Afspelen op deze pc (VLC)">💻</button><span class="epplay">▶</span></div>`).join("")}</div></div>`);
    backdrop(d);
    $("#mbox").querySelectorAll("[data-s]").forEach((b) => b.addEventListener("click", () => show(+b.dataset.s)));
    $("#mbox").querySelectorAll("[data-e]").forEach((r) => r.addEventListener("click", (ev) => {
      const ep = season.episodes[+r.dataset.e];
      if (ev.target.closest(".dlbtn")) { toast("Download gestart…"); return; }
      if (ev.target.closest(".pcbtn")) pcPlay(item, ep); else play(item, ep);
    }));
    $("#m-fav").addEventListener("click", () => toggleFav(item).then(closeModal));
  };
  show(0);
}

$("#grid").addEventListener("click", (e) => {
  const c = e.target.closest(".card"); if (!c) return;
  const it = S.items[+c.dataset.i]; if (!it) return;
  if (e.target.closest(".pcbtn")) { pcPlay(it); return; }
  if (e.target.closest(".gidsbtn")) { openGuide(it); return; }
  if (e.target.closest(".arcbtn")) { openArchive(it); return; }
  if (it.kind === "live" && it.extra?.archive && it.now && Date.now() / 1000 - it.now.start > 180) { openLiveChoice(it); return; }
  if (it.kind === "live" || it.extra?.playable) play(it);
  else if (it.kind === "series") openSeries(it);
  else openMovie(it);
});

/* ---------- navigatie ---------- */
$("#views").addEventListener("click", async (e) => {
  const b = e.target.closest("button"); if (!b) return;
  document.querySelectorAll("#views button").forEach((x) => x.classList.toggle("on", x === b));
  S.kind = b.dataset.kind; S.cat = null;
  const now = S.kind === "now", guide = S.kind === "guide";
  $("#nowview").classList.toggle("hidden", !now);
  $("#guideview").classList.toggle("hidden", !guide);
  $("main").classList.toggle("guidemode", guide);
  $("#grid").classList.toggle("hidden", now || guide);
  $("#more").classList.toggle("hidden", now || guide);
  $("#cats").classList.toggle("hidden", now);
  $(".catlabel").classList.toggle("hidden", now);
  if (now) $("#filters").classList.add("hidden");
  $("header").classList.toggle("hidden", now);
  if (now) { renderNow(true); loadRefresh(); return; }
  if (guide) { S.cat = localStorage.getItem("gidscat") || null; loadSchedules(); $("#count").textContent = ""; }
  await loadCats(); loadItems(true);
});
$("#cats").addEventListener("click", (e) => {
  const c = e.target.closest(".cat"); if (!c) return;
  S.cat = c.dataset.id || null;
  if (S.kind === "guide") { try { localStorage.setItem("gidscat", S.cat || ""); } catch { /* geen opslag */ } }
  document.querySelectorAll("#cats .cat").forEach((x) => x.classList.toggle("on", x === c));
  loadItems(true);
});
let searchTimer;
$("#search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { S.q = $("#search").value.trim(); loadItems(true); }, 350);
});
$("main").addEventListener("scroll", () => {
  const m = $("main");
  if (m.scrollTop + m.clientHeight > m.scrollHeight - 600) loadItems(false);
});

/* ---------- status van alle tv's ---------- */
const LANGS = [["nl", "Nederlands"], ["en", "Engels"], ["de", "Duits"], ["fr", "Frans"], ["es", "Spaans"], ["tr", "Turks"], ["ar", "Arabisch"], ["pl", "Pools"]];
function trackLabel(t) { return [t.lang, t.title].filter(Boolean).join(" – ") || `Spoor ${t.id}`; }
const trackVal = (v) => (v === "" || v == null ? null : /^\d+$/.test(v) ? +v : v);
const playingTvs = () => S.tvs.filter((t) => t.online && t.status?.playing);

async function ctl(tvId, action, value) {
  try { await api("/api/tvs/control", { id: tvId, action, value }); }
  catch (e) { toast(e.message); }
  setTimeout(pollTvs, tvId === "pi" ? 150 : 700);
}

let pollTimer;
async function pollTvs() {
  clearTimeout(pollTimer);
  try {
    S.tvs = await api("/api/tvs");
    // gekozen tv's die niet (meer) bestaan weglaten, bijv. "pi" op een server zonder eigen scherm
    const ids = S.tvs.map((t) => t.id);
    if (S.tvs.length && !S.targets.every((t) => ids.includes(t))) {
      S.targets = S.targets.filter((t) => ids.includes(t));
      if (!S.targets.length) S.targets = [ids[0]];
    }
    renderTargets();
    renderFooter();
    $("#nowdot").classList.toggle("hidden", !playingTvs().length);
    if (S.kind === "now") renderNow();
    const err = S.tvs.find((t) => t.status?.error)?.status.error;
    if (err && err !== S.lastErr) toast(err, 5000);
    S.lastErr = err;
  } catch { /* stil */ }
  pollTimer = setTimeout(pollTvs, document.hidden ? 10000 : 2000);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) pollTvs(); });

/* Balk onderaan: de gekozen tv als die speelt, anders de eerste tv die speelt */
function footerTv() {
  return S.targets.map(tvById).find((t) => t?.online && t.status?.playing) || playingTvs()[0];
}
function fillTracks(sel, type, tracks, noneLabel) {
  const list = tracks.filter((t) => t.type === type);
  const cur = list.find((t) => t.selected);
  const html = (noneLabel ? `<option value="">${noneLabel}</option>` : "") +
    list.map((t) => `<option value="${esc(t.id)}" ${t.selected ? "selected" : ""}>${esc(trackLabel(t))}</option>`).join("");
  if (sel.dataset.html !== html) { sel.innerHTML = html; sel.dataset.html = html; }
  if (document.activeElement !== sel) sel.value = cur ? String(cur.id) : "";
  sel.classList.toggle("hidden", !list.length);
}
function renderFooter() {
  const tv = footerTv();
  $("#np").classList.toggle("hidden", !tv);
  if (!tv) return;
  const st = tv.status;
  S.footerTv = tv.id;
  const multi = S.tvs.length > 1;
  $("#nptext").textContent = (multi ? tv.name + ": " : "") + (st.paused ? "⏸ " : "") + (st.title || "");
  $("#nptime").textContent = st.duration ? `${mmss(st.position)} / ${mmss(st.duration)}` : "";
  const live = st.kind ? st.kind === "live" : !st.duration;
  document.querySelectorAll("#np .liveonly").forEach((b) => b.classList.toggle("hidden", !live));
  document.querySelectorAll('#np [data-cmd^="seek"]').forEach((b) => b.classList.toggle("hidden", live));
  fillTracks($("#subsel"), "sub", st.tracks || [], "Ondertitels uit");
  fillTracks($("#audsel"), "audio", st.tracks || [], "");
}
$("#np").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-cmd]"); if (!b || !S.footerTv) return;
  ctl(S.footerTv, b.dataset.cmd);
});
$("#subsel").addEventListener("change", (e) => S.footerTv && ctl(S.footerTv, "sub", trackVal(e.target.value)));
$("#audsel").addEventListener("change", (e) => S.footerTv && ctl(S.footerTv, "audio", trackVal(e.target.value)));
$(".nptitle").addEventListener("click", () => $('#views [data-kind="now"]').click());

/* ---------- nu bezig: een kaart per tv ---------- */
const OPEN = {};   // per tv: welke panelen openstaan
let nowKey = "";

function renderNow(force) {
  const key = JSON.stringify(S.guide || {}) + JSON.stringify(S.schedules || []) + JSON.stringify(S.schedLog || []) + JSON.stringify(S.refresh || {}) + JSON.stringify(S.vpn || {}) + JSON.stringify(S.tvs.map((t) => [t.id, t.name, t.online, t.standby, t.atv_paired, t.app_version, t.update, t.wol, S.tvs.filter((x) => x.online).length, t.status?.playing, t.status?.item_id, t.status?.title,
    (t.status?.tracks || []).map((x) => x.id + x.type).join(), t.status?.sub_delay != null, OPEN[t.id]])) + S.updKey;
  const editing = document.activeElement && $("#nowview").contains(document.activeElement) &&
    ["INPUT", "SELECT"].includes(document.activeElement.tagName) && document.activeElement.type !== "range";
  if ((force || key !== nowKey) && !(editing && !force)) {
    nowKey = key;
    const multiPlaying = playingTvs().length > 1;
    $("#nowview").innerHTML =
      (multiPlaying ? `<div class="allbar"><span class="muted">${playingTvs().length} tv's spelen iets af</span><button data-all="pause">⏸ Alles pauzeren</button><button data-all="stop" class="stop">■ Alles stoppen</button></div>` : "") +
      S.tvs.map(tvCardHtml).join("") +
      `<p class="muted hint">Nog een tv toevoegen? Installeer de IPTVPi-app op een Android-tv (Downloader → <b>${esc(location.host)}/apk</b>), open hem en koppel met dezelfde sleutel. Hij verschijnt dan hier.` +
      (DESKTOP ? "" : ` Op een Windows-pc: <a href="/exe">download IPTVPi voor Windows</a> (speelt af zonder VLC).`) + `</p>` +
      schedulesHtml() + refreshHtml(S.refresh) + vpnHtml(S.vpn) + updateHtml(S.update) + guideHtml(S.guide);
  }
  S.tvs.forEach(updateCard);
}

function tvCardHtml(tv) {
  const st = tv.status || {};
  const o = OPEN[tv.id] || {};
  const head = `<div class="tvhead"><span class="dot ${tv.online ? (st.playing ? "" : "idle") : "off"}"></span>
      <b class="tvname">${esc(tvLabel(tv))}</b><span class="muted">${tv.type === "pi" ? "Raspberry Pi" : tv.type === "windows" ? "Windows-pc" : esc(tv.model || "Android-tv")}${tv.online ? "" : " · uit / app niet open"}</span>
      ${tv.type !== "pi" ? `<span class="muted">· app ${esc(tv.app_version || "oude versie")}${tv.ip ? ` · ${esc(tv.ip)}` : ""}</span>` : ""}
      <span class="grow"></span>
      ${powerBtns(tv)}
      ${tv.update && tv.online ? `<button class="play" data-act="updapp" title="Nieuwe versie van de app installeren">⟳ App bijwerken</button>` : ""}
      <button data-act="rename" title="Naam wijzigen">✎</button>
      <button data-act="settings" class="${o.settings ? "on" : ""}" title="Instellingen voor deze tv">⚙ Instellingen</button>
      ${tv.type !== "pi" && !tv.online ? `<button data-act="forget" title="Uit de lijst halen">🗑</button>` : ""}</div>`;
  let body;
  if (st.playing) {
    const live = st.kind === "live";
    const art = st.logo ? `style="background-image:url('${esc(st.logo).replace(/'/g, "%27")}')"` : "";
    body = `<div class="npcard"><div class="art ${live ? "live" : ""}" ${art}>${st.logo ? "" : live ? "📺" : "🎬"}</div>
      <div class="body"><div class="muted">${live ? "Live tv" : st.kind === "series" ? "Serie" : st.kind === "archive" ? "🕘 Terugkijken" : "Film"}</div>
        <h2>${esc(st.title)}</h2>
        <div class="np-epg"></div>
        ${live ? `<div class="muted np-buf"></div>` : `<div class="prog" data-act="seekbar"><div></div></div><div class="times"><span class="np-pos"></span><span class="np-dur"></span></div>`}
        <div class="ctrls">
          ${live ? "" : `<button data-c="seek_back">⟲ 10 s</button>`}
          <button class="big np-pause" data-act="pause">⏸ Pauze</button>
          ${live ? "" : `<button data-c="seek_fwd">30 s ⟳</button><button data-act="skip2" title="Reclameblok overslaan: 2 minuten vooruit">⏭ 2 min</button>`}
          ${live ? `<button data-c="zap_prev">▲ Vorige</button><button data-c="zap_next">▼ Volgende</button>` : ""}
          ${live && st.archive_days ? `<button data-act="restart" title="Het programma dat nu loopt vanaf het begin">⟲ Begin opnieuw</button><button data-act="archive">🕘 Terugkijken</button>` : ""}
          <button data-c="stop" class="stop">■ Stop</button>
          <span class="volgrp"><button data-c="vol_down" title="Zachter">🔉 −</button><span class="np-volpct"></span><button data-c="vol_up" title="Harder">🔊 +</button></span>
          <button data-act="audio" class="${o.audio ? "on" : ""}">🔊 Geluid & ondertitels</button>
          ${S.tvs.filter((t) => t.id !== tv.id && t.online).length ? `<button data-act="move" class="${o.move ? "on" : ""}">➜ Verder kijken op…</button>` : ""}
          <button data-act="pc" class="pconly">💻 Ook op pc</button>
        </div>
      </div></div>
      ${o.move ? moveHtml(tv) : ""}
      ${o.audio ? audioHtml(st) : ""}`;
  } else if (!tv.online) {
    body = `<div class="idlebox muted">${tv.type === "windows" ? "Deze pc staat uit of de IPTVPi-app is niet geopend." : "Deze tv staat uit of de IPTVPi-app is niet geopend. Open de app op de tv om hem te bedienen."}</div>`;
  } else {
    const l = tv.type === "pi" ? st.last : null;
    const vol = (tv.type === "android" && tv.online) || tv.atv_paired
      ? `<span class="volgrp"><button data-c="vol_down" title="Zachter">🔉 −</button><span class="np-volpct">${st.volume >= 0 && st.volume != null ? st.volume + "%" : ""}</span><button data-c="vol_up" title="Harder">🔊 +</button></span>` : "";
    body = `<div class="idlebox"><span class="muted">Er speelt niets.</span>${vol}
      ${l ? `<button class="play" data-act="resume">▶ Verder met ${esc(l.title)}</button>` : ""}
      <button data-act="target">Kies als tv om op af te spelen</button></div>`;
  }
  return `<section class="tvcard ${tv.online ? "" : "offline"}" data-tv="${esc(tv.id)}">${head}${body}${o.settings ? settingsHtml(tv) : ""}</section>`;
}

function powerBtns(tv) {
  if (!tv.can_power) return "";
  if (tv.type === "pi") return `<button data-act="pwron" title="Tv aanzetten en naar de Pi schakelen">⏻ Aan</button><button data-act="pwroff" title="Tv uitzetten (stopt ook het afspelen)">⏻ Uit</button>`;
  // Android: altijd beide knoppen; in stand-by blijft de app vaak nog verbonden
  const pair = tv.atv_paired ? "" : `<button data-act="atvpair" title="Eenmalig koppelen zodat de Pi deze tv betrouwbaar aan- en uitzet (zoals de Google TV-app)">🔗 Aan/uit koppelen</button>`;
  return `${tv.standby ? '<span class="badge">stand-by</span>' : ""}<button data-act="pwron" title="${tv.wol ? "Tv aanzetten (ook via Wake-on-LAN)" : "Tv aanzetten"}">⏻ Aan</button>` +
    (tv.online && !tv.standby ? `<button data-act="pwroff" title="Tv uitzetten (stand-by)">⏻ Uit</button>` : "") + pair;
}

function moveHtml(tv) {
  const others = S.tvs.filter((t) => t.id !== tv.id && t.online);
  const st = tv.status || {};
  const where = st.kind === "live" ? "dezelfde zender" : st.duration ? `vanaf ${mmss(st.position)}` : "";
  return `<div class="panel"><h3>Verder kijken op… <span class="muted">${esc(where)}, ${esc(tv.name)} stopt dan</span></h3>
    <div class="inline">${others.map((t) => `<button class="play" data-act="moveto" data-to="${esc(t.id)}">➜ ${esc(tvLabel(t))}</button>`).join("")}</div></div>`;
}

function audioHtml(st) {
  const subs = (st.tracks || []).filter((t) => t.type === "sub");
  const auds = (st.tracks || []).filter((t) => t.type === "audio");
  return `<div class="panel"><div class="grid2">
    <label>Volume</label><div class="inline"><input type="range" class="np-vol" min="0" max="${st.sub_delay != null ? 150 : 100}" step="5"><span class="np-volv"></span><button data-c="mute">🔇 Dempen</button></div>
    <label>Ondertitels</label><div class="inline"><select class="np-sub"><option value="">Uit</option>${subs.map((t) => `<option value="${esc(t.id)}" ${t.selected ? "selected" : ""}>${esc(trackLabel(t))}</option>`).join("")}</select>
      ${subs.length ? "" : '<span class="muted">Geen ondertitels bij deze uitzending</span>'}</div>
    <label>Ondertitelgrootte</label><div class="inline"><button data-act="szmin">A−</button><span class="np-szv"></span><button data-act="szplus">A+</button></div>
    ${st.sub_delay != null ? `<label>Ondertitels loopt voor/achter</label><div class="inline"><button data-act="dlmin">− 0,5 s</button><span class="np-dlv"></span><button data-act="dlplus">+ 0,5 s</button><button data-act="dl0">Reset</button></div>` : ""}
    <label>Audiospoor</label><div class="inline"><select class="np-aud">${auds.map((t) => `<option value="${esc(t.id)}" ${t.selected ? "selected" : ""}>${esc(trackLabel(t))}</option>`).join("") || "<option>Standaard</option>"}</select></div>
  </div></div>`;
}

function settingsHtml(tv) {
  const cfg = tv.settings || {};
  const opt = (sel) => LANGS.map(([c, n]) => `<option value="${c}" ${sel === c ? "selected" : ""}>${n}</option>`).join("");
  const sl = cfg.subtitle_languages || ["nl", "en"], al = cfg.audio_languages || ["nl", "en"];
  return `<div class="panel"><h3>Instellingen voor ${esc(tv.name)}</h3><div class="grid2">
    <label>Ondertitels</label><div class="inline"><label class="inline plain"><input type="checkbox" class="set-subon" ${cfg.subtitles_enabled !== false ? "checked" : ""}> Automatisch aanzetten als ze er zijn</label></div>
    <label>Voorkeurstaal ondertitels</label><div class="inline"><select class="set-sl1">${opt(sl[0])}</select> daarna <select class="set-sl2">${opt(sl[1])}</select></div>
    <label>Voorkeurstaal geluid</label><div class="inline"><select class="set-al1">${opt(al[0])}</select> daarna <select class="set-al2">${opt(al[1])}</select></div>
    <label>Kleur ondertitels</label><div class="inline"><select class="set-color"><option value="wit" ${cfg.subtitle_color !== "geel" ? "selected" : ""}>Wit</option><option value="geel" ${cfg.subtitle_color === "geel" ? "selected" : ""}>Geel</option></select></div>
    <label>Ondertitelgrootte</label><div class="inline"><input type="range" class="set-size" min="30" max="80" step="2" value="${cfg.subtitle_size || 46}"><span class="set-sizev">${cfg.subtitle_size || 46}</span></div>
    <label></label><div class="inline"><button class="play" data-act="save">Opslaan</button><span class="muted">${tv.type === "pi" ? "Geldt vanaf de volgende film of zender." : "Wordt meteen toegepast."}</span></div>
  </div></div>`;
}

function guideHtml(g) {
  if (!g) return "";
  const res = (g.status && g.status.results) || {};
  const line = (url) => {
    const r = res[url];
    if (!r) return "";
    return r.error ? `<span class="err">mislukt: ${esc(r.error)}</span>` : `<span class="muted">${r.channels} zenders gekoppeld</span>`;
  };
  const urlOf = { nl: "NL1", be: "BE2", de: "DE1", uk: "UK1" };
  const presetUrl = (k) => Object.keys(res).find((u) => u.includes(`epg_ripper_${urlOf[k]}`));
  return `<section class="tvcard" id="guidebox"><div class="tvhead"><b>📅 Extra tv-gids</b><span class="muted">gratis gidsen, automatisch gekoppeld op zendernaam</span></div>
    <div class="guides">${g.presets.map((p) => `<label class="plain gline"><input type="checkbox" class="g-preset" value="${esc(p.key)}" ${p.on ? "checked" : ""}><span>${esc(p.label)}${presetUrl(p.key) ? "<br>" + line(presetUrl(p.key)) : ""}</span></label>`).join("")}</div>
    <div class="grid2"><label>Eigen gids (XMLTV-link)</label><div><input type="url" class="g-url" placeholder="https://…/gids.xml.gz" value="${esc((g.urls || [])[0] || "")}" style="width:100%;max-width:520px">${(g.urls || [])[0] ? " " + line(g.urls[0]) : ""}</div>
    <label></label><div class="inline"><button class="play" id="g-save">Opslaan en gids ophalen</button>
      <span class="muted">${g.busy ? esc(g.message || "Bezig…") : g.status && g.status.time ? "Laatst opgehaald " + new Date(g.status.time * 1000).toLocaleString("nl-NL", { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "Nog niet opgehaald"}</span></div></div>
  </section>`;
}
async function loadGuide() { try { S.guide = await api("/api/guide"); if (S.kind === "now") renderNow(); } catch { /* oude Pi */ } }

function updateHtml(u) {
  u = u || {};
  const t = u.time ? new Date(u.time * 1000).toLocaleString("nl-NL", { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "";
  return `<section class="tvcard"><div class="tvhead"><b>Updates van de Pi</b></div><div class="grid2">
    <label>Status</label><div id="upd-msg">${u.requested ? "Bijwerken aangevraagd…" : esc(u.message || "Onbekend")}${t ? ` <span class="muted">(${t})</span>` : ""}</div>
    <label></label><div class="inline"><button class="play" id="upd-now">Nu bijwerken</button><span class="muted">Stopt wat er op de Pi speelt als er een nieuwe versie is.</span></div>
  </div></section>`;
}

function updateCard(tv) {
  const card = $(`#nowview [data-tv="${CSS.escape(tv.id)}"]`);
  const st = tv.status || {};
  if (!card || !st.playing) return;
  const q = (s) => card.querySelector(s);
  if (q(".np-pause")) q(".np-pause").textContent = st.paused ? "▶ Verder" : "⏸ Pauze";
  if (st.duration && q(".prog")) {
    q(".prog div").style.width = `${Math.min(100, (st.position / st.duration) * 100)}%`;
    q(".np-pos").textContent = mmss(st.position);
    q(".np-dur").textContent = `${mmss(st.duration)}  (nog ${mmss(st.duration - st.position)})`;
  }
  if (q(".np-buf")) {
    const c = Math.floor(st.cache_seconds || 0);
    q(".np-buf").textContent = st.buffering ? "Bufferen…" : st.paused ? `Gepauzeerd${c ? ` — ${c >= 60 ? Math.floor(c / 60) + " min" : c + " s"} bewaard` : ""}` : "";
  }
  if (q(".np-epg") && st.epg?.length) {
    q(".np-epg").innerHTML = st.epg.map((e, i) => `<div class="epgnow"><span>${i ? "Straks" : "Nu"} ${new Date(e.start * 1000).toLocaleTimeString("nl-NL", { hour: "2-digit", minute: "2-digit" })}</span>${esc(e.title || "")}</div>`).join("");
  }
  if (q(".np-volpct") && st.volume != null && st.volume >= 0) q(".np-volpct").textContent = Math.round(st.volume) + "%";
  const vv = q(".np-vol");
  if (vv && document.activeElement !== vv && st.volume != null) { vv.value = st.volume; q(".np-volv").textContent = Math.round(st.volume) + "%"; }
  if (q(".np-szv")) q(".np-szv").textContent = `${(+(st.sub_scale || 1)).toFixed(1)}x`;
  if (q(".np-dlv")) q(".np-dlv").textContent = `${(+(st.sub_delay || 0)).toFixed(1)} s`;
}

/* Alle knoppen in 'Nu bezig' via één luisteraar */
$("#nowview").addEventListener("click", async (e) => {
  const all = e.target.closest("[data-all]");
  if (all) {
    for (const tv of playingTvs()) {
      await api("/api/tvs/control", all.dataset.all === "pause" ? { id: tv.id, action: "set_pause", value: true } : { id: tv.id, action: "stop" }).catch(() => {});
    }
    setTimeout(pollTvs, 600); return;
  }
  const del = e.target.closest(".sch-del");
  if (del) { await api("/api/schedules/delete", { id: del.dataset.sid }).catch((err) => toast(err.message)); loadSchedules(); return; }
  if (e.target.closest("#g-save")) {
    const box = $("#guidebox");
    const presets = [...box.querySelectorAll(".g-preset:checked")].map((x) => x.value);
    const url = box.querySelector(".g-url").value.trim();
    try {
      const r = await api("/api/guide", { presets, urls: url ? [url] : [] });
      toast(r.message, 6000);
      S.guide = Object.assign({}, S.guide, { busy: true, message: "Gids ophalen…" }); renderNow(true);
      const poll = setInterval(async () => { await loadGuide(); if (!S.guide.busy) { clearInterval(poll); renderNow(true); toast("✓ Tv-gids bijgewerkt"); } }, 4000);
    } catch (err) { toast(err.message, 6000); }
    return;
  }
  if (e.target.closest("#rf-now")) { refreshNow(); return; }
  if (e.target.closest("#upd-now")) {
    try { S.update = await api("/api/update", {}); $("#upd-msg").textContent = "Bijwerken aangevraagd…"; toast("Zoeken naar updates…"); }
    catch (err) { toast(err.message); }
    return;
  }
  const card = e.target.closest("[data-tv]"); if (!card) return;
  const tv = tvById(card.dataset.tv); if (!tv) return;
  const st = tv.status || {};
  const c = e.target.closest("[data-c]");
  if (c) { ctl(tv.id, c.dataset.c); return; }
  const a = e.target.closest("[data-act]"); if (!a) return;
  const o = (OPEN[tv.id] = OPEN[tv.id] || {});
  switch (a.dataset.act) {
    case "pause": ctl(tv.id, "set_pause", !st.paused); break;
    case "seekbar": {
      const r = a.getBoundingClientRect();
      if (st.duration) ctl(tv.id, "seek", ((e.clientX - r.left) / r.width) * st.duration);
      break;
    }
    case "audio": o.audio = !o.audio; renderNow(true); break;
    case "move": o.move = !o.move; renderNow(true); break;
    case "skip2": ctl(tv.id, "seek", (st.position || 0) + 120); break;
    case "archive": openArchive({ id: st.item_id, name: (st.title || "").split(" - ")[0], logo: st.logo }); break;
    case "restart": {
      try {
        const d = await api(`/api/archive?id=${encodeURIComponent(st.item_id)}`);
        const now = (d.programs || []).find((p) => p.now) || (d.programs || []).slice(-1)[0];
        if (!now) { toast("Dit programma is niet terug te kijken"); break; }
        playArchive({ id: st.item_id, name: (st.title || "").split(" - ")[0] }, now, false, [tv.id]);
      } catch (err) { toast(err.message, 5000); }
      break;
    }
    case "moveto": {
      const to = tvById(a.dataset.to);
      toast(`Verder kijken op ${to ? to.name : "andere tv"}…`);
      try {
        const r = await api("/api/tvs/move", { from: tv.id, to: [a.dataset.to] });
        o.move = false;
        toast(`➜ ${st.title} speelt nu verder op ${r.started.join(", ")}`, 4000);
      } catch (err) { toast(`Lukt niet: ${err.message}`, 6000); }
      setTimeout(pollTvs, 800);
      break;
    }
    case "atvpair": {
      if (!confirm(`${tv.name} koppelen voor aan/uit via het netwerk?\n\nDe tv moet aan staan. Er verschijnt zo een code van 6 tekens op de tv.`)) break;
      try {
        toast("Verbinden met de tv…");
        await api("/api/tvs/atv_pair", { id: tv.id, step: "start" });
        for (let tries = 0; tries < 3; tries++) {
          const code = prompt(`Typ de code die nu op ${tv.name} staat (6 tekens):`);
          if (!code) break;
          try {
            const r = await api("/api/tvs/atv_pair", { id: tv.id, step: "finish", code });
            toast("✓ " + r.message, 6000); pollTvs(); break;
          } catch (err) { toast(err.message, 6000); if (!/opnieuw/.test(err.message)) break; }
        }
      } catch (err) { toast(err.message, 8000); }
      break;
    }
    case "pwron":
    case "pwroff": {
      const on = a.dataset.act === "pwron";
      if (!on && st.playing && !confirm(`${tv.name} uitzetten? Wat er speelt stopt dan.`)) break;
      toast(on ? `${tv.name} aanzetten…` : `${tv.name} uitzetten…`, 20000);
      try { const r = await api("/api/tvs/power", { id: tv.id, on }); toast(r.message || "✓", 5000); }
      catch (err) { toast(err.message, 7000); }
      setTimeout(pollTvs, 1500);
      break;
    }
    case "settings": o.settings = !o.settings; renderNow(true); break;
    case "szmin": ctl(tv.id, "sub_scale", Math.round(((+st.sub_scale || 1) - 0.1) * 10) / 10); break;
    case "szplus": ctl(tv.id, "sub_scale", Math.round(((+st.sub_scale || 1) + 0.1) * 10) / 10); break;
    case "dlmin": ctl(tv.id, "sub_delay", (+st.sub_delay || 0) - 0.5); break;
    case "dlplus": ctl(tv.id, "sub_delay", (+st.sub_delay || 0) + 0.5); break;
    case "dl0": ctl(tv.id, "sub_delay", 0); break;
    case "pc": pcPlay({ id: st.item_id }, st.episode); break;
    case "updapp":
      try {
        await api("/api/tvs/control", { id: tv.id, action: "update_app" });
        toast(`${tv.name} downloadt de nieuwe app. Druk daarna op de tv op "Installeren" of "Bijwerken".`, 8000);
      } catch (err) { toast(err.message); }
      break;
    case "target": setTarget(tv.id); toast(`Afspelen gaat nu naar ${tv.name}`); break;
    case "resume": {
      const l = st.last; toast(`Starten op ${tv.name}: ${l.title}`);
      api("/api/tvs/play", { targets: [tv.id], item_id: l.item_id, episode: l.episode || null, resume: true })
        .then(() => setTimeout(pollTvs, 600)).catch((err) => toast(err.message, 5000));
      break;
    }
    case "rename": {
      const name = prompt("Nieuwe naam voor deze tv (bijv. Slaapkamer):", tv.name);
      if (name && name.trim() && name.trim() !== tv.name) {
        try { await api("/api/tvs/rename", { id: tv.id, name: name.trim() }); toast("✓ Naam gewijzigd"); pollTvs(); }
        catch (err) { toast(err.message); }
      }
      break;
    }
    case "forget":
      if (confirm(`${tv.name} uit de lijst halen? Opent de app op die tv weer, dan komt hij vanzelf terug.`)) {
        await api("/api/tvs/forget", { id: tv.id }).catch((err) => toast(err.message)); pollTvs();
      }
      break;
    case "save": {
      const v = (s) => card.querySelector(s);
      const body = {
        subtitles_enabled: v(".set-subon").checked,
        subtitle_languages: [...new Set([v(".set-sl1").value, v(".set-sl2").value])],
        audio_languages: [...new Set([v(".set-al1").value, v(".set-al2").value])],
        subtitle_size: +v(".set-size").value,
        subtitle_color: v(".set-color").value,
      };
      try { tv.settings = await api("/api/tvs/settings", { id: tv.id, settings: body }); toast(`✓ Opgeslagen voor ${tv.name}`); }
      catch (err) { toast(err.message); }
      break;
    }
  }
});
$("#nowview").addEventListener("input", (e) => {
  const card = e.target.closest("[data-tv]"); if (!card) return;
  if (e.target.classList.contains("set-size")) card.querySelector(".set-sizev").textContent = e.target.value;
  if (e.target.classList.contains("np-vol")) card.querySelector(".np-volv").textContent = e.target.value + "%";
});
$("#nowview").addEventListener("change", (e) => {
  const card = e.target.closest("[data-tv]"); if (!card) return;
  const id = card.dataset.tv;
  if (e.target.classList.contains("np-vol")) ctl(id, "volume", +e.target.value);
  if (e.target.classList.contains("np-sub")) ctl(id, "sub", trackVal(e.target.value));
  if (e.target.classList.contains("np-aud")) ctl(id, "audio", trackVal(e.target.value));
});

/* ---------- start ---------- */
async function start() {
  const who = await fetch("/api/remote/whoami").then((r) => r.json()).catch(() => ({}));
  if (!who.paired) return showPair();
  if (new URLSearchParams(location.search).get("next") === "tv") { location.href = "/tv"; return; }
  document.title = `IPTVPi – ${who.name || ""}`;
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem("targets") || "null") || (localStorage.getItem("target") ? [localStorage.getItem("target")] : null); } catch { /* geen opslag */ }
  S.targets = Array.isArray(saved) && saved.length && !saved.includes("all") ? saved : [DESKTOP ? DESKTOP.id : "pi"];
  if (DESKTOP) document.body.classList.add("desktop");
  $("#pair").classList.add("hidden"); $("#app").classList.remove("hidden");
  api("/api/update").then((u) => { S.update = u; S.updKey = u.message; }).catch(() => {});
  loadGuide(); loadSchedules(); loadRefresh(); setInterval(loadSchedules, 20000);
  await pollTvs();
  await loadCats(); loadItems(true);
}
// start() wordt aangeroepen aan het eind van remote-gids.js
