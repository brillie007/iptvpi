/* IPTVPi tv-interface: bediening met pijltjes, OK, terug en kleurtoetsen. */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const hhmm = (t) => new Date(t * 1000).toLocaleTimeString("nl-NL", { hour: "2-digit", minute: "2-digit" });
const mmss = (s) => { s = Math.floor(s); const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h}:${String(m).padStart(2, "0")}` : `${m} min`; };

/* In de Android-tv-app draait deze interface in een WebView; de tv speelt zelf af. */
const ANDROID = typeof window.IPTVAndroid !== "undefined";

async function api(path, body) {
  const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json", "X-IPTV-Remote": "1" }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `Fout ${r.status}`);
  return data;
}

const S = {
  view: "live", zone: "menu", menuIdx: 0,
  cats: [], catIdx: 0, items: [], itemIdx: 0, itemsDone: false, loading: false,
  query: "", status: null, overlay: null, settingsRows: [],
};
const VIEWS = ["live", "guide", "movie", "series", "favorites", "search", "settings"];
const PAGE = 200;

/* ---------------- toast & klok ---------------- */
let toastTimer;
function toast(msg, ms = 2500) {
  const t = $("#toast"); t.textContent = msg; t.classList.remove("hidden");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.add("hidden"), ms);
}
function tick() { $("#clock").textContent = new Date().toLocaleTimeString("nl-NL", { hour: "2-digit", minute: "2-digit" }); }
setInterval(tick, 5000); tick();

/* ---------------- status / eerste keer ---------------- */
async function refreshStatus() {
  try {
    const st = await api("/api/status");
    const first = !S.status;
    const hadSources = S.status && S.status.sources.length;
    S.status = st;
    const sync = st.sync;
    const errs = Object.keys(sync.errors || {}).length;
    $("#sync-status").textContent = sync.running ? sync.message : errs ? `⚠ ${errs} bron(nen) met fouten`
      : st.portal_url && st.portal.error ? "⚠ Geen verbinding met het portaal" : "";
    const noSources = st.sources.length === 0;
    $("#setup").classList.toggle("hidden", !noSources);
    if (noSources) {
      $("#setup-id").textContent = st.device_id;
      $("#setup-key").textContent = st.device_key;
      $("#setup-offline").classList.toggle("hidden", !st.portal_url || st.portal.connected);
      $("#setup-portal").textContent = st.portal_url ? st.portal_url.replace(/^https?:\/\//, "") : "het portaal (nog niet ingesteld)";
    }
    // Nieuwe bronnen of net klaar met synchroniseren -> lijst verversen
    if (!first && ((!hadSources && !noSources) || (S.wasSyncing && !sync.running))) loadCats();
    S.wasSyncing = sync.running;
    if (S.view === "settings") renderSettings();
  } catch (e) { /* backend start nog op */ }
}
setInterval(refreshStatus, 5000);

/* ---------------- menu ---------------- */
function renderMenu() {
  document.querySelectorAll("#menu .mi").forEach((el, i) => {
    el.classList.toggle("sel", i === S.menuIdx);
    el.classList.toggle("active", el.dataset.view === S.view);
  });
}
function setView(view) {
  S.view = view; S.catIdx = 0; S.itemIdx = 0; S.items = []; S.cats = [];
  const main = $("main");
  main.classList.toggle("wide", view !== "live" && view !== "settings");
  main.classList.toggle("nocats", ["favorites", "search", "settings"].includes(view));
  main.classList.toggle("guide", view === "guide");
  $("footer .play-hint").classList.toggle("hidden", view === "settings" || view === "guide");
  $("footer .guide-hint").classList.toggle("hidden", view !== "guide");
  renderMenu();
  $("#detail").innerHTML = "";
  if (view === "settings") { renderSettings(); return; }
  if (view === "search") { renderItems(); openSearch(); return; }
  if (view === "favorites") { loadItems(true); return; }
  loadCats();
}

/* ---------------- categorieën ---------------- */
async function loadCats() {
  if (!["live", "movie", "series", "guide"].includes(S.view)) { if (S.view === "favorites") loadItems(true); return; }
  const view = S.view;
  let cats = await api(`/api/categories?kind=${view === "guide" ? "live" : view}`).catch(() => []);
  if (view !== S.view) return;
  if (view === "guide") {
    cats = [{ id: G_FAV, name: "★ Favorieten", loaded: 0 }, ...cats];
    let saved = null; try { saved = localStorage.getItem("tvgidscat"); } catch { /* geen opslag */ }
    const i = cats.findIndex((c) => c.id === saved);
    S.catIdx = i >= 0 ? i : 1 < cats.length ? 1 : 0;
  }
  const multi = new Set(cats.map((c) => c.source_id)).size > 1;
  const names = {};
  (S.status?.sources || []).forEach((s) => (names[s.id] = s.name));
  S.cats = cats.map((c) => ({ ...c, label: multi ? `${c.name}` : c.name, src: multi ? names[c.source_id] : "" }));
  if (S.catIdx >= S.cats.length) S.catIdx = 0;
  renderCats();
  loadItems(true);
}
function renderCats() {
  const el = $("#cats");
  if (!S.cats.length) { el.innerHTML = `<div class="empty">Geen categorieën</div>`; return; }
  let lastSrc = null;
  el.innerHTML = S.cats.map((c, i) => {
    let head = "";
    if (c.src && c.src !== lastSrc) { head = `<div class="row muted" style="font-size:20px">${esc(c.src)}</div>`; lastSrc = c.src; }
    const count = c.loaded ? c.count : "";
    return `${head}<div class="row ${i === S.catIdx ? "sel" : ""}" data-i="${i}">${esc(c.label)}<span class="count">${count}</span></div>`;
  }).join("");
  scrollSel(el);
}

/* ---------------- items ---------------- */
let loadTimer;
function loadItemsSoon() { clearTimeout(loadTimer); loadTimer = setTimeout(() => loadItems(true), 220); }

async function loadItems(reset) {
  if (S.view === "guide") return loadGuideGrid(reset);
  if (reset) { S.items = []; S.itemIdx = 0; S.itemsDone = false; renderItems(true); }
  if (S.itemsDone || S.loading) return;
  const view = S.view;
  const p = new URLSearchParams({ offset: S.items.length, limit: PAGE });
  if (view === "favorites") p.set("kind", "favorites");
  else if (view === "search") { if (!S.query) return; p.set("q", S.query); }
  else { const c = S.cats[S.catIdx]; if (!c) { renderItems(); return; } p.set("category", c.id); }
  const catAtStart = S.catIdx;
  S.loading = true;
  try {
    const rows = await api(`/api/items?${p}`);
    if (view !== S.view || catAtStart !== S.catIdx) return;
    S.items = S.items.concat(rows);
    if (rows.length < PAGE) S.itemsDone = true;
    renderItems();
  } catch (e) { toast(e.message); }
  finally { S.loading = false; }
}

function isGrid() { return S.view === "movie" || S.view === "series"; }
function gridCols() { return 5; }  // 5 posters per regel (gelijk aan style.css)

function renderItems(loading) {
  const el = $("#items");
  if (S.view === "search") {
    el.innerHTML = `<div class="row muted">Zoeken: <b style="color:var(--text)">${esc(S.query || "…")}</b> &nbsp; (OK op het menu om opnieuw te zoeken)</div>` + listHtml();
    scrollSel(el); updateDetail(); return;
  }
  if (loading) { el.innerHTML = `<div class="empty">Laden…</div>`; return; }
  if (!S.items.length) { el.innerHTML = `<div class="empty">${S.view === "favorites" ? "Nog geen favorieten. Druk op de gele knop bij een zender of film." : "Geen items"}</div>`; return; }
  el.innerHTML = isGrid() ? gridHtml() : listHtml();
  scrollSel(el);
  updateDetail();
}
function listHtml() {
  const now = Date.now() / 1000;
  return S.items.map((it, i) => {
    const n = it.now;
    let sub = "", bar = "";
    if (n) { sub = `${hhmm(n.start)} ${esc(n.title)}`; const pct = Math.max(0, Math.min(100, ((now - n.start) / (n.stop - n.start)) * 100));
      bar = `<div class="bar"><i style="width:${pct}%"></i></div>`; }
    else if (it.kind !== "live") sub = it.kind === "movie" ? "Film" : "Serie";
    // Bij zoeken en favorieten: laten zien uit welke bron het komt
    if ((S.view === "search" || S.view === "favorites") && (S.status?.sources || []).length > 1) {
      const src = S.status.sources.find((s) => s.id === it.id.split(":")[0]);
      if (src) sub = `<span style="color:var(--accent)">${esc(src.name)}</span>${sub ? " · " + sub : ""}`;
    }
    const img = it.logo ? `<img loading="lazy" src="${esc(it.logo)}" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'noimg'}))">` : `<div class="noimg"></div>`;
    return `<div class="row ch ${i === S.itemIdx ? "sel" : ""}"><span class="num">${it.number ?? ""}</span>${img}
      <div class="t"><b>${esc(it.name)} ${it.fav ? '<span class="star">★</span>' : ""}${it.extra?.archive ? '<span class="arc" title="Terugkijken">🕘</span>' : ""}</b><small>${sub}</small>${bar}</div></div>`;
  }).join("");
}
function gridHtml() {
  return `<div class="grid">` + S.items.map((it, i) => {
    const bg = it.logo ? `style="background-image:url('${esc(it.logo).replace(/'/g, "%27")}')"` : "";
    return `<div class="card ${i === S.itemIdx ? "sel" : ""}"><div class="poster" ${bg}>${it.logo ? "" : "🎬"}</div>
      <div class="cap">${it.fav ? '<span class="star">★</span> ' : ""}${esc(it.name)}</div></div>`;
  }).join("") + `</div>`;
}

function scrollSel(container) {
  const sel = container.querySelector(".sel");
  if (sel) sel.scrollIntoView({ block: "nearest" });
}
function updateSel(container, sel, idx) {
  container.querySelectorAll(sel).forEach((el, i) => el.classList.toggle("sel", i === idx));
  scrollSel(container);
}

/* ---------------- detailpaneel (EPG) ---------------- */
let detailTimer;
function updateDetail() {
  if (S.view !== "live" && S.view !== "favorites" && S.view !== "search") return;
  clearTimeout(detailTimer);
  const it = S.items[S.itemIdx];
  const el = $("#detail");
  if (!it) { el.innerHTML = ""; return; }
  el.innerHTML = `<h2>${esc(it.name)}</h2><div class="muted">Gids laden…</div>`;
  if (it.kind !== "live") { el.innerHTML = `<h2>${esc(it.name)}</h2><div class="muted">${it.kind === "movie" ? "Film" : "Serie"} — druk op OK</div>`; return; }
  detailTimer = setTimeout(async () => {
    const progs = await api(`/api/epg?id=${encodeURIComponent(it.id)}`).catch(() => []);
    if (S.items[S.itemIdx] !== it) return;
    const now = Date.now() / 1000;
    const hint = it.extra?.archive ? `<div class="archint">🕘 Terugkijken of vanaf het begin: druk op ▶ (pijl rechts)</div>` : "";
    el.innerHTML = `<h2>${esc(it.name)}</h2>${hint}` + (progs.length ? progs.map((p) =>
      `<div class="prog ${p.start <= now && p.stop > now ? "now" : ""}"><div class="tm">${hhmm(p.start)} – ${hhmm(p.stop)}</div>
       <div>${esc(p.title)}</div>${p.descr ? `<p>${esc(p.descr)}</p>` : ""}</div>`).join("") : `<div class="muted">Geen gidsinformatie</div>`);
  }, 300);
}

/* ---------------- instellingen ---------------- */
const SUB_LANGS = [["nl", "en"], ["en", "nl"], ["nl"], ["en"], ["de", "en"], ["fr", "en"], ["tr", "en"], ["ar", "en"], ["pl", "en"]];
const SUB_SIZES = [36, 42, 46, 52, 60, 70];
function renderSettings() {
  const st = S.status;
  if (!st) return;
  const s = st.settings;
  const rows = [
    { label: "Device ID", value: st.device_id },
    { label: "Sleutel", value: st.device_key },
    { label: "Portaal", value: st.portal_url ? `${st.portal_url} — ${st.portal.connected ? "verbonden" : "niet verbonden"}` : "niet ingesteld (lokale sources.json)" },
    ...st.sources.map((src) => ({ label: `Bron: ${src.name}`, value: `${src.type.toUpperCase()}${st.sync.errors?.[src.id] ? " — ⚠ " + st.sync.errors[src.id] : " — ok"}` })),
    { label: "Ververs nu", value: st.sync.running ? st.sync.message : "Druk op OK om alle bronnen en de gids opnieuw te laden", action: "sync" },
    { label: "Ondertitels", value: s.subtitles_enabled ? "Aan (als ze beschikbaar zijn)" : "Uit (aanzetten met rode knop tijdens kijken)", action: "subs" },
    { label: "Ondertiteltaal", value: (s.subtitle_languages || []).join(" → "), action: "sublang" },
    { label: "Grootte ondertitels", value: String(s.subtitle_size), action: "subsize" },
    { label: "Bediening via pc", value: st.remote ? `Open ${st.remote.url || st.remote.host_url} in Edge of Chrome — sleutel ${st.device_key}` : "Uit (zet PC_BEDIENING=aan in iptv-config.txt)" },
    { label: "Raspberry Pi Connect", value: connectText(st.connect) },
    { label: "VPN", value: vpnText(st.vpn) },
    { label: "Versie", value: st.version },
    { label: "Updates", value: updateText(st.update), action: "update" },
  ];
  S.settingsRows = rows;
  if (S.itemIdx >= rows.length) S.itemIdx = 0;
  $("#items").innerHTML = rows.map((r, i) => `<div class="row set ${i === S.itemIdx ? "sel" : ""}"><span>${esc(r.label)}</span><b>${esc(r.value)}</b></div>`).join("");
  $("#detail").innerHTML = `<h2>Hoe koppelen?</h2><p class="muted">Ga naar het portaal, log in met Device ID en sleutel en voeg daar je playlists toe.
    Wijzigingen komen binnen een minuut op de tv. Ondertitel-instellingen uit het portaal gaan voor op wat je hier kiest.</p>`;
}
function vpnText(v) {
  if (!v || !v.available) return "Niet beschikbaar";
  if (!v.configured) return "Niet ingesteld — instellen via de webinterface (Nu bezig → VPN)";
  if (!v.enabled) return "Uit";
  const srv = v.name || v.endpoint || "";
  return (v.connected ? `Verbonden met ${srv}` : v.pending ? "Bezig met verbinden…" : `Niet verbonden (${srv})`) + (v.required ? " · alleen kijken via VPN" : "");
}
function updateText(u) {
  if (!u) return "";
  if (u.requested) return "Bijwerken aangevraagd…";
  const t = u.time ? ` (${new Date(u.time * 1000).toLocaleString("nl-NL", { weekday: "short", hour: "2-digit", minute: "2-digit" })})` : "";
  return `${u.message || ""}${t} — druk op OK om nu bij te werken`;
}
function connectText(c) {
  const s = (c && c.state) || "off";
  if (s === "linked") return "Gekoppeld — beheer op afstand via connect.raspberrypi.com";
  if (s === "pending" && c.url) return `Nog niet gekoppeld: open ${c.url} op je telefoon en log in met je Raspberry Pi ID`;
  if (s === "starting") return "Bezig met starten…";
  if (s === "missing") return "Niet geïnstalleerd";
  return "Uit (zet CONNECT=aan in iptv-config.txt)";
}
async function settingsAction(row) {
  const s = S.status.settings;
  if (row.action === "sync") { await api("/api/sync", { force: true }); toast("Verversen gestart"); }
  if (row.action === "update") { await api("/api/update", {}); toast("Zoeken naar updates… Het beeld kan zo even herstarten."); }
  if (row.action === "subs") await api("/api/settings", { subtitles_enabled: !s.subtitles_enabled });
  if (row.action === "sublang") {
    const cur = JSON.stringify(s.subtitle_languages); const i = SUB_LANGS.findIndex((l) => JSON.stringify(l) === cur);
    await api("/api/settings", { subtitle_languages: SUB_LANGS[(i + 1) % SUB_LANGS.length] });
  }
  if (row.action === "subsize") { const i = SUB_SIZES.indexOf(s.subtitle_size); await api("/api/settings", { subtitle_size: SUB_SIZES[(i + 1) % SUB_SIZES.length] }); }
  await refreshStatus();
}

/* ---------------- afspelen ---------------- */
async function play(item, episode, resume = true, archive = null) {
  toast(`Starten: ${item.name}${episode ? " – " + episode.name : ""}${archive ? " – " + archive.title : ""}`, 3000);
  if (ANDROID) {
    // De tv speelt zelf af: haal het stream-adres bij de Pi en geef het aan de app
    try {
      const st = await api("/api/pcstream", { item_id: item.id, episode: episode || null, archive });
      if (!resume) st.resume = 0;
      st.title = st.title || item.name;
      window.IPTVAndroid.play(JSON.stringify(st));
    } catch (e) { toast(`Afspelen mislukt: ${e.message}`, 5000); }
    return;
  }
  try { await api("/api/play", { item_id: item.id, episode: episode || null, resume, archive }); }
  catch (e) { toast(`Afspelen mislukt: ${e.message}`, 5000); }
}

/* ---------------- terugkijken ---------------- */
function dayLabel(t) {
  const d = new Date(t * 1000), today = new Date();
  const diff = Math.round((new Date(today.toDateString()) - new Date(d.toDateString())) / 86400000);
  if (diff === 0) return "Vandaag";
  if (diff === 1) return "Gisteren";
  return d.toLocaleDateString("nl-NL", { weekday: "long", day: "numeric", month: "short" });
}
async function openArchive(item) {
  $("#overlay").innerHTML = `<h1>🕘 ${esc(item.name)}</h1><div class="muted">Gids laden…</div>`;
  $("#overlay").classList.remove("hidden");
  S.overlay = { type: "loading" };
  try {
    const data = await api(`/api/archive?id=${encodeURIComponent(item.id)}`);
    if (S.overlay?.type !== "loading") return;
    const progs = data.programs || [];
    if (!progs.length) throw new Error("Er is (nog) niets terug te kijken op deze zender");
    const days = [...new Set(progs.map((p) => dayLabel(p.start)))].map((label) => ({ label, progs: progs.filter((p) => dayLabel(p.start) === label) }));
    const d = days.length - 1;
    S.overlay = { type: "archive", item, days, zone: "eps", s: d, e: days[d].progs.length - 1 };
    renderArchive();
  } catch (e) { closeOverlay(); toast(e.message, 4000); }
}
function renderArchive() {
  const o = S.overlay, day = o.days[o.s];
  $("#overlay").innerHTML = `<h1>🕘 ${esc(o.item.name)} terugkijken</h1>
    <div class="muted">OK = afspelen · bij het programma van nu begint hij vooraan</div>
    <div class="cols"><div class="seasons zone ${o.zone === "seasons" ? "focus" : ""}">${o.days.map((x, i) => `<div class="row ${i === o.s ? "sel" : ""}">${esc(x.label)}<span class="count">${x.progs.length}</span></div>`).join("")}</div>
    <div class="eps zone ${o.zone === "eps" ? "focus" : ""}">${day.progs.map((p, i) => `<div class="row ${i === o.e ? "sel" : ""}"><span class="num">${hhmm(p.start)}</span>${esc(p.title)}${p.now ? '<span class="count live">nu</span>' : p.resume > 60 ? `<span class="count">verder ${mmss(p.resume)}</span>` : ""}</div>`).join("")}</div></div>`;
  document.querySelectorAll("#overlay .zone").forEach(scrollSel);
}

/* ---------------- overlays: film, serie, zoeken ---------------- */
function closeOverlay() { S.overlay = null; $("#overlay").classList.add("hidden"); $("#overlay").innerHTML = ""; $("#overlay").style.backgroundImage = ""; }

/* Omschrijving, score en andere gegevens van een film of serie */
function metaLine(d) {
  return [d.year, d.rating ? `★ ${d.rating}` : "", d.duration, d.genre].filter(Boolean).map(esc).join("  ·  ");
}
function shorten(t, n) { t = String(t || ""); return t.length > n ? t.slice(0, n - 1).replace(/[ ,]+[^ ,]*$/, "") + "…" : t; }
function detailHtml(d, plotMax = 700) {
  return `<div class="meta">${metaLine(d)}</div>
    ${d.plot ? `<p class="plot">${esc(shorten(d.plot, plotMax))}</p>` : `<p class="plot muted">Geen omschrijving beschikbaar.</p>`}
    ${d.director ? `<div class="credit"><span>Regie</span> ${esc(shorten(d.director, 80))}</div>` : ""}
    ${d.cast ? `<div class="credit"><span>Met</span> ${esc(shorten(d.cast, 160))}</div>` : ""}`;
}
function setBackdrop(d) {
  const o = $("#overlay");
  o.style.backgroundImage = d && d.backdrop ? `linear-gradient(90deg, #05070cf5 35%, #05070cbb), url("${encodeURI(d.backdrop)}")` : "";
}

async function openMovie(item) {
  $("#overlay").innerHTML = `<h1>${esc(item.name)}</h1><div class="muted">Gegevens laden…</div>`;
  $("#overlay").classList.remove("hidden");
  S.overlay = { type: "loading" };
  const info = await api(`/api/item?id=${encodeURIComponent(item.id)}`).catch(() => item);
  if (S.overlay?.type !== "loading") return;  // al weggedrukt
  const d = info.details || info.extra || {};
  const btns = [];
  if (info.resume > 60) btns.push({ label: `▶ Verder kijken (${mmss(info.resume)})`, run: () => play(item, null, true) });
  btns.push({ label: info.resume > 60 ? "⟲ Vanaf het begin" : "▶ Afspelen", run: () => play(item, null, false) });
  btns.push({ label: item.fav ? "★ Uit favorieten" : "☆ Favoriet", run: () => toggleFav(item) });
  S.overlay = { type: "movie", btns, idx: 0 };
  const poster = d.poster || info.logo;
  const img = poster ? `<img class="poster" src="${esc(poster)}" onerror="this.remove()">` : "";
  setBackdrop(d);
  $("#overlay").innerHTML = `<div class="moviebox">${img}<div class="mtext"><h1>${esc(info.name)}</h1>${detailHtml(d)}
    <div id="ovbtns" class="zone focus" style="width:600px;margin-top:30px">${btns.map((b, i) => `<div class="row ${i === 0 ? "sel" : ""}">${esc(b.label)}</div>`).join("")}</div></div></div>`;
}

async function openSeries(item) {
  $("#overlay").innerHTML = `<h1>${esc(item.name)}</h1><div class="muted">Afleveringen laden…</div>`;
  $("#overlay").classList.remove("hidden");
  S.overlay = { type: "loading" };
  try {
    const [info, det] = await Promise.all([
      api(`/api/series?id=${encodeURIComponent(item.id)}`),
      api(`/api/item?id=${encodeURIComponent(item.id)}`).catch(() => ({})),
    ]);
    if (S.overlay?.type !== "loading") return;
    if (!info.seasons.length) throw new Error("Geen afleveringen gevonden");
    info.details = Object.assign({}, det.details || {}, Object.fromEntries(
      ["plot", "rating", "year", "genre", "duration", "director", "cast", "backdrop"].filter((k) => info[k]).map((k) => [k, info[k]])));
    S.overlay = { type: "series", item, info, zone: "seasons", s: 0, e: 0 };
    renderSeries();
  } catch (e) { closeOverlay(); toast(e.message, 4000); }
}
function renderSeries() {
  const o = S.overlay, season = o.info.seasons[o.s];
  setBackdrop(o.info.details);
  $("#overlay").innerHTML = `<h1>${esc(o.info.name)}</h1><div class="seriesmeta">${detailHtml(o.info.details || { plot: o.info.plot }, 330)}</div>
    <div class="cols"><div class="seasons zone ${o.zone === "seasons" ? "focus" : ""}">${o.info.seasons.map((s, i) => `<div class="row ${i === o.s ? "sel" : ""}">${esc(s.name)}<span class="count">${s.episodes.length}</span></div>`).join("")}</div>
    <div class="eps zone ${o.zone === "eps" ? "focus" : ""}">${season.episodes.map((e, i) => `<div class="row ${i === o.e ? "sel" : ""}">${e.num ? `<span class="num">${e.num}</span>` : ""}${esc(e.name)}${e.duration ? `<span class="count">${esc(e.duration)}</span>` : ""}</div>`).join("")}</div></div>`;
  document.querySelectorAll("#overlay .zone").forEach(scrollSel);
}

const KEYS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890".split("").concat(["␣", "⌫", "WIS", "ZOEK"]);
function openSearch() {
  S.overlay = { type: "search", idx: 0, text: S.query };
  renderSearch();
  $("#overlay").classList.remove("hidden");
}
function renderSearch() {
  const o = S.overlay;
  $("#overlay").innerHTML = `<h1>Zoeken</h1><div class="searchbox">${esc(o.text)}<span style="color:var(--accent)">▏</span></div>
    <div class="kbd zone focus">${KEYS.map((k, i) => `<div class="row ${k === "ZOEK" ? "wide3" : k === "WIS" ? "wide2" : ""} ${i === o.idx ? "sel" : ""}">${k}</div>`).join("")}</div>
    <p class="muted">Zoekt in zenders, films en series van al je bronnen. Een toetsenbord werkt ook.</p>`;
}
function searchKey(k) {
  const o = S.overlay;
  if (k === "␣") o.text += " ";
  else if (k === "⌫") o.text = o.text.slice(0, -1);
  else if (k === "WIS") o.text = "";
  else if (k === "ZOEK") { S.query = o.text.trim(); closeOverlay(); S.zone = "items"; focusZones(); loadItems(true); return; }
  else o.text += k.toLowerCase();
  renderSearch();
}

async function toggleFav(item) {
  if (!item) return;
  const r = await api("/api/favorite", { item_id: item.id });
  item.fav = r.fav;
  toast(r.fav ? "★ Toegevoegd aan favorieten" : "Verwijderd uit favorieten");
  if (S.overlay?.type === "movie") closeOverlay();
  if (S.view === "favorites") loadItems(true); else renderItems();
}

/* ---------------- tv-gids: alle zenders met hun programma's ---------------- */
const G_FAV = "__fav";
const G_WIN = 150 * 60;          // zichtbaar tijdvak: 2,5 uur
const G_DAYS = [-1, 0, 1, 2, 3, 4, 5, 6];
const G = { day: 0, rows: [], next: 0, loading: false, req: 0, from: 0, to: 0, ws: 0, t: 0, ch: 0, sched: [] };
const half = (t) => Math.floor(t / 1800) * 1800;
function gRange(off) {
  const d = new Date(); d.setHours(0, 0, 0, 0); d.setDate(d.getDate() + off);
  const f = d.getTime() / 1000;
  return [f, f + 30 * 3600];          // tot 06:00 de volgende ochtend
}
function gDayName(off) {
  if (off === 0) return "Vandaag";
  if (off === -1) return "Gisteren";
  if (off === 1) return "Morgen";
  return new Date(gRange(off)[0] * 1000).toLocaleDateString("nl-NL", { weekday: "long", day: "numeric", month: "long" });
}
function gClampWin() { G.ws = Math.max(G.from, Math.min(G.ws, G.to - G_WIN)); }
function gEnsureVisible() {
  if (G.t < G.ws || G.t >= G.ws + G_WIN - 20 * 60) { G.ws = half(G.t) - 30 * 60; gClampWin(); }
}

async function loadGuideGrid(reset) {
  if (reset) {
    [G.from, G.to] = gRange(G.day);
    const now = Date.now() / 1000;
    if (!G.t || G.t < G.from || G.t >= G.to) G.t = G.day === 0 ? now : G.from + 20 * 3600;
    G.ws = half(G.t) - 30 * 60; gClampWin();
    G.rows = []; G.next = 0; G.ch = 0; G.loading = false; G.req++;
    api("/api/schedules").then((x) => { G.sched = x; if (S.view === "guide") renderGuide(); }).catch(() => {});
    $("#items").innerHTML = `<div class="empty">Gids laden…</div>`;
  }
  if (G.loading || G.next == null) return;
  const c = S.cats[S.catIdx];
  if (!c) return;
  G.loading = true;
  const req = G.req;
  const p = new URLSearchParams({ from: G.from, to: G.to, cursor: G.next, limit: 40 });
  if (c.id === G_FAV) p.set("fav", "1"); else p.set("category", c.id);
  try {
    const d = await api(`/api/guidegrid?${p}`);
    if (req !== G.req) return;
    G.rows = G.rows.concat(d.rows); G.next = d.next;
  } catch (e) { if (req === G.req) toast(e.message, 4000); G.next = null; }
  if (req !== G.req) return;
  G.loading = false;
  renderGuide();
}

/* Het programma op de zender van de cursor dat bij tijdstip G.t hoort */
function gSel(row = G.rows[G.ch]) {
  if (!row || !row.programs.length) return null;
  return row.programs.find((p) => p.start <= G.t && G.t < p.stop) || row.programs.find((p) => p.start > G.t) || row.programs[row.programs.length - 1];
}
const gPlanned = (row, p) => G.sched.find((x) => x.item_id === row.id && x.start === p.start);

function renderGuide() {
  const el = $("#items");
  if (!G.rows.length) {
    el.innerHTML = `<div class="tgtitle"><b>📅 ${esc(gDayName(G.day))}</b></div><div class="empty">${G.loading ? "Gids laden…" :
      S.cats[S.catIdx]?.id === G_FAV ? "Geen favoriete zenders met gidsgegevens. Markeer zenders met de gele knop." : "Geen zenders met gidsgegevens in deze categorie."}</div>`;
    return;
  }
  const focus = S.zone === "items";
  const lineW = el.clientWidth - 24 - 250;
  const px = lineW / (G_WIN / 60);
  const nowT = Date.now() / 1000;
  const sel = gSel();
  let ticks = "";
  for (let t = G.ws; t < G.ws + G_WIN; t += 1800) ticks += `<span class="tgtick" style="left:${((t - G.ws) / 60) * px}px">${hhmm(t)}</span>`;
  // alleen de rijen rond de cursor tekenen (snel op de Pi)
  const first = Math.max(0, Math.min(G.ch - 3, G.rows.length - 7)), last = Math.min(G.rows.length, first + 7);
  const rows = G.rows.slice(first, last).map((r, k) => {
    const ri = first + k;
    const blocks = r.programs.map((p) => {
      const a = Math.max(p.start, G.ws), b = Math.min(p.stop, G.ws + G_WIN);
      if (b <= a) return "";
      const isSel = ri === G.ch && p === sel;
      const cls = [p.stop <= nowT ? "past" : p.start <= nowT ? "now" : "", isSel ? "sel" : "", gPlanned(r, p) ? "planned" : ""].join(" ");
      return `<div class="tgp ${cls}" style="left:${((a - G.ws) / 60) * px}px;width:${Math.max(3, ((b - a) / 60) * px - 4)}px">
        <b>${gPlanned(r, p) ? "⏰ " : ""}${esc(p.title || "")}</b><small>${hhmm(p.start)}${p.stop <= nowT && r.archive ? " · 🕘" : ""}</small></div>`;
    }).join("");
    const nl = nowT > G.ws && nowT < G.ws + G_WIN ? `<div class="tgnow" style="left:${((nowT - G.ws) / 60) * px}px"></div>` : "";
    return `<div class="tgrow ${ri === G.ch ? "cur" : ""}"><div class="tgch">${r.logo ? `<img src="${esc(r.logo)}" onerror="this.remove()">` : ""}<span>${r.fav ? '<span class="star">★</span> ' : ""}${esc(r.name)}</span></div>
      <div class="tgline" style="width:${lineW}px">${blocks}${nl}</div></div>`;
  }).join("");
  const r = G.rows[G.ch];
  let info = "";
  if (sel) {
    const what = sel.stop <= nowT ? (r.archive ? "OK = terugkijken" : "al uitgezonden") : sel.start <= nowT ? (r.archive ? "OK = live kijken of vanaf het begin" : "OK = kijken")
      : gPlanned(r, sel) ? "⏰ gepland · OK = niet meer overschakelen" : "OK = automatisch overschakelen als het begint";
    info = `<div class="tginfo"><div class="tm">${esc(r.name)} · ${hhmm(sel.start)} – ${hhmm(sel.stop)} · <span class="what">${what}</span></div>
      <b>${esc(sel.title || "")}</b>${sel.descr ? `<p>${esc(sel.descr)}</p>` : ""}</div>`;
  }
  el.innerHTML = `<div class="tgtitle"><b>📅 ${esc(gDayName(G.day))}</b><span class="muted">${esc(S.cats[S.catIdx]?.name || "")} · zender ${G.ch + 1} van ${G.rows.length}${G.next != null ? "+" : ""}</span></div>
    <div class="tg ${focus ? "focus" : ""}"><div class="tgrow tgruler"><div class="tgch"></div><div class="tgline" style="width:${lineW}px">${ticks}</div></div>${rows}</div>${info}`;
  if (G.ch > G.rows.length - 10) loadGuideGrid(false);
}

function guideKey(k) {
  const row = G.rows[G.ch];
  const sel = gSel();
  if (k === "ArrowUp" || k === "ArrowDown" || k === "PageUp" || k === "PageDown" || k === "ChannelUp" || k === "ChannelDown") {
    const d = { ArrowUp: -1, ArrowDown: 1, PageUp: -7, PageDown: 7, ChannelUp: -7, ChannelDown: 7 }[k];
    G.ch = moveIn(G.rows.length, G.ch, d);
    const p = gSel(); if (p && p.start > G.t) G.t = Math.max(G.t, p.start);
    gEnsureVisible(); renderGuide(); return;
  }
  if (k === "ArrowRight") {
    if (!sel) return;
    const nx = row.programs.find((p) => p.start >= sel.stop);
    if (nx && nx.start < G.to) { G.t = nx.start; gEnsureVisible(); renderGuide(); }
    else toast("Einde van deze dag — groene knop = volgende dag", 2500);
    return;
  }
  if (k === "ArrowLeft") {
    const pv = sel && [...row.programs].reverse().find((p) => p.stop <= sel.start);
    if (pv && pv.stop > G.from) { G.t = Math.max(pv.start, G.from); gEnsureVisible(); renderGuide(); }
    else { S.zone = "cats"; focusZones(); renderGuide(); }
    return;
  }
  if (k === "Escape") { S.zone = "cats"; focusZones(); renderGuide(); return; }
  if (k === "s" || k === "S" || k === "ColorF0Red" || k === "a" || k === "A" || k === "ColorF1Green") {
    const d = (k === "s" || k === "S" || k === "ColorF0Red") ? -1 : 1;
    const i = G_DAYS.indexOf(G.day) + d;
    if (i < 0 || i >= G_DAYS.length) { toast(d < 0 ? "Verder terug gaat de gids niet" : "Verder vooruit is er geen gids", 2500); return; }
    const tod = G.t - gRange(G.day)[0];
    G.day = G_DAYS[i]; G.t = gRange(G.day)[0] + Math.min(tod, 24 * 3600 - 1);
    const keepCh = G.ch;
    loadGuideGrid(true).then(() => { G.ch = Math.min(keepCh, Math.max(0, G.rows.length - 1)); renderGuide(); });
    return;
  }
  if (k === "Enter" && row && sel) openGuideAction(row, sel);
}

function openGuideAction(row, p) {
  const nowT = Date.now() / 1000;
  const item = { id: row.id, name: row.name, logo: row.logo, kind: "live", extra: { archive: row.archive } };
  const btns = [];
  if (p.start <= nowT && nowT < p.stop) {
    btns.push({ label: "▶ Live kijken", run: () => play(item) });
    if (row.archive) btns.push({ label: "⟲ Vanaf het begin", run: () => gArchive(item, p, false) });
  } else if (p.stop <= nowT) {
    if (!row.archive) { toast("Al uitgezonden — deze zender heeft geen terugkijken", 3000); return; }
    btns.push({ label: "🕘 Terugkijken", run: () => gArchive(item, p, true) });
  } else {
    const planned = gPlanned(row, p);
    btns.push(planned
      ? { label: "✕ Niet meer overschakelen", run: async () => { await api("/api/schedules/delete", { id: planned.id }).catch((e) => toast(e.message)); gReloadSched(); toast("Geannuleerd"); } }
      : { label: `⏰ Om ${hhmm(p.start)} naar ${row.name} schakelen`, run: async () => {
          try {
            await api("/api/schedules", { item_id: row.id, start: p.start, stop: p.stop, title: p.title, targets: ["self"] });
            toast(`⏰ Om ${hhmm(p.start)} schakelt deze tv naar ${row.name}`, 4000); gReloadSched();
          } catch (e) { toast(e.message, 4000); }
        } });
  }
  btns.push({ label: "Annuleren", run: () => {} });
  S.overlay = { type: "gact", btns, idx: 0 };
  $("#overlay").innerHTML = `<h1>${esc(p.title || "Programma")}</h1>
    <div class="muted">${esc(row.name)} · ${esc(gDayName(G.day))} · ${hhmm(p.start)} – ${hhmm(p.stop)}</div>
    ${p.descr ? `<p class="plot" style="max-width:1400px;margin-top:20px">${esc(p.descr)}</p>` : ""}
    ${p.start > nowT ? '<p class="muted">Als het begint, stopt wat er speelt en schakelt deze tv over (staat hij uit, dan gaat hij eerst aan).</p>' : ""}
    <div id="ovbtns" class="zone focus" style="width:760px;margin-top:30px">${btns.map((b, i) => `<div class="row ${i === 0 ? "sel" : ""}">${esc(b.label)}</div>`).join("")}</div>`;
  $("#overlay").classList.remove("hidden");
}
async function gReloadSched() { G.sched = await api("/api/schedules").catch(() => G.sched); if (S.view === "guide") renderGuide(); }
async function gArchive(item, p, resume) {
  try {
    const d = await api(`/api/archive?id=${encodeURIComponent(item.id)}`);
    const hit = (d.programs || []).find((x) => Math.abs(x.start - p.start) < 300);
    if (!hit) { toast("Dit programma is (nog) niet terug te kijken bij je provider", 4000); return; }
    play(item, null, resume, hit);
  } catch (e) { toast(e.message, 4000); }
}
setInterval(() => { if (S.view === "guide" && !S.overlay && G.rows.length) renderGuide(); }, 60000);

/* ---------------- toetsen ---------------- */
function focusZones() {
  ["menu", "cats", "items"].forEach((z) => $(`#${z}`).classList.toggle("focus", S.zone === z));
  const wasFull = $("main").classList.contains("gfull");
  $("main").classList.toggle("gfull", S.view === "guide" && S.zone === "items");
  if (S.view === "guide" && wasFull !== $("main").classList.contains("gfull") && G.rows.length) renderGuide();
}

function moveIn(listLen, idx, delta) { return Math.max(0, Math.min(listLen - 1, idx + delta)); }

function onKey(e) {
  let k = e.key;
  if (k === "Backspace" || k === "BrowserBack" || k === "GoBack") k = "Escape";
  if (k === "Select" || k === "Accept" || k === "Execute" || e.keyCode === 13) k = "Enter";
  if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Enter", "Escape", "PageUp", "PageDown", " "].includes(k)) e.preventDefault();

  // Speelt er nog iets terwijl de interface de toetsen krijgt? Dan staat het afspeelvenster
  // achter het menu (geluid loopt door). Eerst vragen: stoppen of terug naar het beeld.
  if (!ANDROID && S.player?.playing && !S.overlay) { openNowPlaying(S.player); return; }
  if (S.overlay) return overlayKey(k, e);

  // Android-tv-app: twee keer Terug in het hoofdmenu = app sluiten
  if (ANDROID && k === "Escape" && S.zone === "menu") {
    if (Date.now() - (S.lastBack || 0) < 2000) { window.IPTVAndroid.exit(); return; }
    S.lastBack = Date.now(); toast("Nogmaals terug om af te sluiten", 2000); return;
  }

  if (k === "f" || k === "F" || k === "ColorF2Yellow") {
    if (S.zone === "items" && S.view === "guide") {
      const r = G.rows[G.ch];
      if (r) api("/api/favorite", { item_id: r.id }).then((x) => { r.fav = x.fav; toast(x.fav ? "★ Toegevoegd aan favorieten" : "Verwijderd uit favorieten"); renderGuide(); }).catch((e) => toast(e.message));
    } else if (S.zone === "items" && S.view !== "settings") toggleFav(S.items[S.itemIdx]);
    return;
  }

  if (S.zone === "menu") {
    if (k === "ArrowUp") { S.menuIdx = moveIn(VIEWS.length, S.menuIdx, -1); renderMenu(); }
    else if (k === "ArrowDown") { S.menuIdx = moveIn(VIEWS.length, S.menuIdx, 1); renderMenu(); }
    else if (k === "Enter" || k === "ArrowRight") {
      const v = VIEWS[S.menuIdx];
      if (v !== S.view || v === "search") setView(v);
      if (v === "search") return;
      S.zone = $("main").classList.contains("nocats") ? "items" : "cats"; focusZones();
    }
    return;
  }

  if (S.zone === "cats") {
    if (k === "ArrowUp" || k === "ArrowDown" || k === "PageUp" || k === "PageDown") {
      const d = { ArrowUp: -1, ArrowDown: 1, PageUp: -10, PageDown: 10 }[k];
      S.catIdx = moveIn(S.cats.length, S.catIdx, d);
      updateSel($("#cats"), ".row[data-i]", S.catIdx);
      if (S.view === "guide") { try { localStorage.setItem("tvgidscat", S.cats[S.catIdx].id); } catch { /* geen opslag */ } }
      loadItemsSoon();
    } else if (k === "ArrowLeft" || k === "Escape") { S.zone = "menu"; focusZones(); }
    else if (k === "ArrowRight" || k === "Enter") { if (S.items.length || (S.view === "guide" && G.rows.length)) { S.zone = "items"; focusZones(); } }
    return;
  }

  if (S.zone === "items" && S.view === "guide") { guideKey(k); return; }
  if (S.zone === "items") {
    const n = S.view === "settings" ? S.settingsRows.length : S.items.length;
    const cols = isGrid() ? gridCols() : 1;
    const atLeftEdge = cols === 1 || S.itemIdx % cols === 0;
    let d = 0;
    if (k === "ArrowUp") d = -cols; else if (k === "ArrowDown") d = cols;
    else if (k === "PageUp") d = -cols * 5; else if (k === "PageDown") d = cols * 5;
    else if (k === "ArrowRight" && cols > 1) d = 1;
    else if (k === "ArrowLeft" && !atLeftEdge) d = -1;
    if (d) {
      S.itemIdx = moveIn(n, S.itemIdx, d);
      const sel = S.view === "settings" ? ".row" : isGrid() ? ".card" : ".row.ch";
      updateSel($("#items"), sel, S.itemIdx);
      if (S.view !== "settings") {
        updateDetail();
        if (S.itemIdx > S.items.length - 30) loadItems(false);
      }
      return;
    }
    if (k === "ArrowRight" && cols === 1) {
      const it = S.items[S.itemIdx];
      if (it && it.kind === "live" && it.extra?.archive) { openArchive(it); return; }
    }
    if (k === "ArrowLeft" || k === "Escape") {
      S.zone = $("main").classList.contains("nocats") ? "menu" : "cats"; focusZones(); return;
    }
    if (k === "Enter") {
      if (S.view === "settings") { settingsAction(S.settingsRows[S.itemIdx]); return; }
      const it = S.items[S.itemIdx];
      if (!it) return;
      if (it.kind === "live" || (it.extra && it.extra.playable)) play(it);
      else if (it.kind === "series") openSeries(it);
      else openMovie(it);
    }
  }
}

/* ---------------- er speelt nog iets ---------------- */
async function pollPlayer() {
  try { S.player = await api("/api/player"); } catch { /* stil */ }
  if (S.overlay?.type === "nowplaying" && !S.player?.playing) closeOverlay();
}
if (!ANDROID) { setInterval(pollPlayer, 1500); pollPlayer(); }

function openNowPlaying(pl) {
  const btns = [
    { label: "■ Stoppen", run: async () => { await api("/api/player/command", { command: "stop" }); S.player = { playing: false }; toast("Gestopt"); } },
    { label: `▶ Terug naar beeld`, run: async () => {
        // Opnieuw starten (op dezelfde plek) geeft een nieuw venster dat weer bovenop staat
        await api("/api/player/command", { command: "stop" });
        await api("/api/play", { item_id: pl.item_id, episode: pl.episode || null, resume: true }).catch((e) => toast(e.message, 4000));
      } },
  ];
  S.overlay = { type: "nowplaying", btns, idx: 0 };
  $("#overlay").innerHTML = `<h1>Er speelt nog iets</h1>
    <div class="muted">${esc(pl.title || "")}</div>
    <div id="ovbtns" class="zone focus" style="width:600px;margin-top:30px">${btns.map((b, i) => `<div class="row ${i === 0 ? "sel" : ""}">${esc(b.label)}</div>`).join("")}</div>
    <p class="muted">Terug = stoppen</p>`;
  $("#overlay").classList.remove("hidden");
}

function overlayKey(k, e) {
  const o = S.overlay;
  if (o.type === "nowplaying") {
    if (k === "ArrowUp" || k === "ArrowDown") { o.idx = moveIn(o.btns.length, o.idx, k === "ArrowUp" ? -1 : 1); updateSel($("#ovbtns"), ".row", o.idx); }
    else if (k === "Enter") { const b = o.btns[o.idx]; closeOverlay(); b.run(); }
    else if (k === "Escape") { closeOverlay(); o.btns[0].run(); }
    return;
  }
  if (o.type === "gact") {
    if (k === "ArrowUp" || k === "ArrowDown") { o.idx = moveIn(o.btns.length, o.idx, k === "ArrowUp" ? -1 : 1); updateSel($("#ovbtns"), ".row", o.idx); }
    else if (k === "Enter") { const b = o.btns[o.idx]; closeOverlay(); b.run(); }
    else if (k === "Escape" || k === "ArrowLeft") closeOverlay();
    return;
  }
  if (o.type === "search" && e.key === "Backspace") { o.text = o.text.slice(0, -1); renderSearch(); return; }
  if (o.type === "archive") {
    const day = o.days[o.s];
    if (k === "Escape") { closeOverlay(); return; }
    if (o.zone === "seasons") {
      if (k === "ArrowUp" || k === "ArrowDown") { o.s = moveIn(o.days.length, o.s, k === "ArrowUp" ? -1 : 1); o.e = Math.max(0, o.days[o.s].progs.length - 1); renderArchive(); }
      else if (k === "ArrowRight" || k === "Enter") { o.zone = "eps"; renderArchive(); }
    } else if (k === "ArrowUp" || k === "ArrowDown" || k === "PageUp" || k === "PageDown") {
      o.e = moveIn(day.progs.length, o.e, { ArrowUp: -1, ArrowDown: 1, PageUp: -10, PageDown: 10 }[k]); renderArchive();
    } else if (k === "ArrowLeft") { o.zone = "seasons"; renderArchive(); }
    else if (k === "Enter") { const p = day.progs[o.e]; closeOverlay(); play(o.item, null, !p.now, p); }
    return;
  }
  if (k === "Escape") {
    if (o.type === "series" && o.zone === "eps") { o.zone = "seasons"; renderSeries(); return; }
    closeOverlay();
    if (o.type === "search" && !S.query) { S.zone = "menu"; focusZones(); }
    return;
  }
  if (o.type === "movie") {
    if (k === "ArrowUp" || k === "ArrowDown") { o.idx = moveIn(o.btns.length, o.idx, k === "ArrowUp" ? -1 : 1); updateSel($("#ovbtns"), ".row", o.idx); }
    else if (k === "Enter") { const b = o.btns[o.idx]; if (!b.label.includes("avoriet")) closeOverlay(); b.run(); }
    return;
  }
  if (o.type === "series") {
    const season = o.info.seasons[o.s];
    if (o.zone === "seasons") {
      if (k === "ArrowUp" || k === "ArrowDown") { o.s = moveIn(o.info.seasons.length, o.s, k === "ArrowUp" ? -1 : 1); o.e = 0; renderSeries(); }
      else if (k === "ArrowRight" || k === "Enter") { o.zone = "eps"; renderSeries(); }
    } else {
      if (k === "ArrowUp" || k === "ArrowDown" || k === "PageUp" || k === "PageDown") {
        o.e = moveIn(season.episodes.length, o.e, { ArrowUp: -1, ArrowDown: 1, PageUp: -10, PageDown: 10 }[k]); renderSeries();
      } else if (k === "ArrowLeft") { o.zone = "seasons"; renderSeries(); }
      else if (k === "Enter") play(o.item, season.episodes[o.e]);
      else if (k === "f" || k === "F") toggleFav(o.item);
    }
    return;
  }
  if (o.type === "search") {
    const cols = 10;
    // Toetsenbord van de gebruiker
    if (e.key.length === 1 && /[\p{L}\p{N} ]/u.test(e.key)) { o.text += e.key.toLowerCase(); renderSearch(); return; }
    if (e.key === "Backspace") { o.text = o.text.slice(0, -1); renderSearch(); return; }
    let d = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -cols, ArrowDown: cols }[k] || 0;
    if (d) { o.idx = moveIn(KEYS.length, o.idx, d); renderSearch(); }
    else if (k === "Enter") searchKey(KEYS[o.idx]);
  }
}

document.addEventListener("keydown", onKey);
document.addEventListener("click", (e) => e.preventDefault(), true);

/* ---------------- start ---------------- */
(async function init() {
  await refreshStatus();
  focusZones();
  setView("live");
})();
