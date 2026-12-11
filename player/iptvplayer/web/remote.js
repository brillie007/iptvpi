/* IPTVPi pc-bediening: bladeren door films, series en zenders en ze op de tv afspelen. */
"use strict";
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const PAGE = 120;
const S = { country: "", kind: "movie", cat: null, q: "", items: [], offset: 0, done: false, loading: false, cats: [], playing: null };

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
  S.cats = S.kind === "favorites" ? [] : await api(`/api/categories?kind=${S.kind}`).catch(() => []);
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
  if (S.cat && !list.some((c) => c.id === S.cat)) S.cat = null;
  const all = `<div class="cat ${S.cat ? "" : "on"}" data-id=""><span>Alles${S.country ? " (filter)" : ""}</span><span></span></div>`;
  const multi = new Set(S.cats.map((c) => c.source_id)).size > 1;
  $("#cats").innerHTML = all + list.map((c) =>
    `<div class="cat ${S.cat === c.id ? "on" : ""}" data-id="${esc(c.id)}"><span>${esc(c.name)}${multi ? ` <small class="muted">· ${esc(c.source_name || c.source_id)}</small>` : ""}</span><span>${c.loaded ? c.count : ""}</span></div>`).join("");
}

$("#fcountry").addEventListener("change", (e) => { S.country = e.target.value; S.cat = null; renderCats(); loadItems(true); });

async function loadItems(reset) {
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
        <div class="info"><div>${it.fav ? '<span class="fav">★</span> ' : ""}${esc(it.name)}</div>${now}</div>
        <button class="pcbtn" title="Afspelen op deze pc (VLC)">💻</button></div>`;
    }
    const img = it.logo ? `style="background-image:url('${esc(it.logo).replace(/'/g, "%27")}')"` : "";
    return `<div class="card" data-i="${idx}"><div class="poster" ${img}>${it.logo ? "" : it.kind === "series" ? "▤" : "🎬"}</div>
      <div class="t" title="${esc(it.name)}">${it.fav ? '<span class="fav">★</span> ' : ""}${esc(it.name)}</div></div>`;
  }).join(""));
}

/* ---------- detail ---------- */
function openModal(html) { $("#mbox").innerHTML = `<button class="close" title="Sluiten">✕</button>` + html; $("#modal").classList.remove("hidden"); }
function closeModal() { $("#modal").classList.add("hidden"); $("#mbox").innerHTML = ""; $("#mbox").style.backgroundImage = ""; }
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal" || e.target.classList.contains("close")) closeModal(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });

async function play(item, episode, resume = true) {
  toast(`Starten op de tv: ${item.name}${episode ? " – " + (episode.name || "") : ""}`);
  try { await api("/api/play", { item_id: item.id, episode: episode || null, resume }); closeModal(); pollPlayer(); }
  catch (e) { toast(`Afspelen mislukt: ${e.message}`, 5000); }
}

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

async function openMovie(item) {
  openModal(`<div><h2>${esc(item.name)}</h2><div class="muted">Gegevens laden…</div></div>`);
  const info = await api(`/api/item?id=${encodeURIComponent(item.id)}`).catch(() => item);
  const d = info.details || info.extra || {};
  const poster = d.poster || info.logo;
  openModal(`${poster ? `<img class="big" src="${esc(poster)}" alt="" referrerpolicy="no-referrer" onerror="this.remove()">` : ""}
    <div><h2>${esc(info.name)}</h2>${detailHtml(d)}
    <div class="acts">
      ${info.resume > 60 ? `<button class="play" id="m-resume">▶ Verder kijken (${mmss(info.resume)})</button><button id="m-start">⟲ Vanaf het begin</button>`
                         : `<button class="play" id="m-start">▶ Afspelen op tv</button>`}
      <button id="m-pc">💻 Afspelen op pc</button>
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
      <div>${season.episodes.map((e, i) => `<div class="ep" data-e="${i}"><span class="n">${esc(e.num ?? "")}</span><span>${esc(e.name)}</span><span class="d">${esc(e.duration || "")}</span><button class="pcbtn" data-pc="${i}" title="Afspelen op deze pc (VLC)">💻</button><span>▶ tv</span></div>`).join("")}</div></div>`);
    backdrop(d);
    $("#mbox").querySelectorAll("[data-s]").forEach((b) => b.addEventListener("click", () => show(+b.dataset.s)));
    $("#mbox").querySelectorAll("[data-e]").forEach((r) => r.addEventListener("click", (ev) => {
      const ep = season.episodes[+r.dataset.e];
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
  if (it.kind === "live" || it.extra?.playable) play(it);
  else if (it.kind === "series") openSeries(it);
  else openMovie(it);
});

/* ---------- navigatie ---------- */
$("#views").addEventListener("click", async (e) => {
  const b = e.target.closest("button"); if (!b) return;
  document.querySelectorAll("#views button").forEach((x) => x.classList.toggle("on", x === b));
  S.kind = b.dataset.kind; S.cat = null;
  const now = S.kind === "now";
  $("#nowview").classList.toggle("hidden", !now);
  $("#grid").classList.toggle("hidden", now);
  $("#more").classList.toggle("hidden", now);
  $("#cats").classList.toggle("hidden", now);
  $(".catlabel").classList.toggle("hidden", now);
  $("header").classList.toggle("hidden", now);
  if (now) { renderNow(true); return; }
  await loadCats(); loadItems(true);
});
$("#cats").addEventListener("click", (e) => {
  const c = e.target.closest(".cat"); if (!c) return;
  S.cat = c.dataset.id || null;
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

/* ---------- nu bezig ---------- */
function trackLabel(t) { return [t.lang, t.title].filter(Boolean).join(" – ") || `Spoor ${t.id}`; }
function fillTracks(sel, type, tracks, noneLabel) {
  const list = tracks.filter((t) => t.type === type);
  const cur = list.find((t) => t.selected);
  const html = (noneLabel ? `<option value="">${noneLabel}</option>` : "") +
    list.map((t) => `<option value="${t.id}" ${t.selected ? "selected" : ""}>${esc(trackLabel(t))}</option>`).join("");
  if (sel.dataset.html !== html) { sel.innerHTML = html; sel.dataset.html = html; }
  if (!cur && noneLabel) sel.value = "";
  sel.classList.toggle("hidden", !list.length);
}
let pollTimer;
async function pollPlayer() {
  clearTimeout(pollTimer);
  try {
    const st = await api("/api/player");
    S.playing = st;
    $("#np").classList.toggle("hidden", !st.playing);
    if (st.playing) {
      $("#nptext").textContent = (st.paused ? "⏸ " : "") + st.title;
      $("#nptime").textContent = st.duration ? `${mmss(st.position)} / ${mmss(st.duration)}` : "";
      const live = st.kind ? st.kind === "live" : !st.duration;
      document.querySelectorAll("#np .liveonly").forEach((b) => b.classList.toggle("hidden", !live));
      document.querySelectorAll('#np [data-cmd^="seek"]').forEach((b) => b.classList.toggle("hidden", live));
      fillTracks($("#subsel"), "sub", st.tracks || [], "Ondertitels uit");
      fillTracks($("#audsel"), "audio", st.tracks || [], "");
    }
    $("#nowdot").classList.toggle("hidden", !st.playing);
    if (S.kind === "now") renderNow();
    if (st.error) toast(st.error, 5000);
  } catch { /* stil */ }
  pollTimer = setTimeout(pollPlayer, document.hidden ? 10000 : 2000);
}
$("#np").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-cmd]"); if (!b) return;
  await api("/api/player/command", { command: b.dataset.cmd }).catch((err) => toast(err.message));
  pollPlayer();
});
$("#subsel").addEventListener("change", (e) => api("/api/player/track", { type: "sub", id: e.target.value ? +e.target.value : null }));
$("#audsel").addEventListener("change", (e) => api("/api/player/track", { type: "audio", id: +e.target.value }));

/* ---------- nu bezig ---------- */
const LANGS = [["nl", "Nederlands"], ["en", "Engels"], ["de", "Duits"], ["fr", "Frans"], ["es", "Spaans"], ["tr", "Turks"], ["ar", "Arabisch"], ["pl", "Pools"]];
let nowKey = "";
async function setProp(prop, value) { await api("/api/player/set", { prop, value }).catch((e) => toast(e.message)); pollPlayer(); }

async function renderNow(force) {
  const st = S.playing || {};
  // Alleen opnieuw opbouwen als er iets anders speelt; anders alleen de bewegende delen bijwerken
  const key = st.playing ? `${st.item_id}|${st.title}|${(st.tracks || []).map((t) => t.id + t.type).join()}` : `none|${st.last?.item_id}`;
  if (force || key !== nowKey) {
    nowKey = key;
    $("#nowview").innerHTML = st.playing ? nowPlayingHtml(st) : nothingHtml(st);
    if (!S.settings) S.settings = await api("/api/remote/settings").catch(() => ({}));
    $("#nowview").insertAdjacentHTML("beforeend", settingsHtml(S.settings || {}));
    $("#nowview").insertAdjacentHTML("beforeend", updateHtml(await api("/api/update").catch(() => ({}))));
    bindNow(st);
  }
  if (st.playing) updateNow(st);
}

function nothingHtml(st) {
  const l = st.last;
  return `<div class="npcard"><div class="body"><h2>Er speelt nu niets</h2>
    <p class="muted">Kies een film, serie of zender, of ga verder met wat je het laatst keek.</p>
    ${l ? `<div class="ctrls"><button class="big" id="np-resume">▶ Verder met ${esc(l.title)}</button></div>` : ""}</div></div>`;
}

function nowPlayingHtml(st) {
  const live = st.kind === "live";
  const art = st.logo ? `style="background-image:url('${esc(st.logo).replace(/'/g, "%27")}')"` : "";
  const subs = (st.tracks || []).filter((t) => t.type === "sub");
  const auds = (st.tracks || []).filter((t) => t.type === "audio");
  return `<div class="npcard"><div class="art ${live ? "live" : ""}" ${art}>${st.logo ? "" : live ? "📺" : "🎬"}</div>
    <div class="body"><div class="muted">${live ? "Live tv" : st.kind === "series" ? "Serie" : "Film"}</div>
      <h2>${esc(st.title)}</h2>
      <div id="np-epg"></div>
      ${live ? `<div class="muted" id="np-buf"></div>` : `<div class="prog" id="np-prog"><div></div></div><div class="times"><span id="np-pos"></span><span id="np-dur"></span></div>`}
      <div class="ctrls">
        ${live ? "" : `<button data-c="seek_back">⟲ 10 s</button>`}
        <button class="big" id="np-pause">⏸ Pauze</button>
        ${live ? "" : `<button data-c="seek_fwd">30 s ⟳</button>`}
        ${live ? `<button data-c="zap_prev">▲ Vorige zender</button><button data-c="zap_next">▼ Volgende zender</button>` : ""}
        <button data-c="stop" class="stop">■ Stoppen</button>
        <button id="np-pc">💻 Ook op pc kijken</button>
      </div>
    </div></div>
    <div class="section"><h3>Geluid en ondertitels</h3><div class="grid2">
      <label>Volume</label><div class="inline"><input type="range" id="np-vol" min="0" max="150" step="5"><span id="np-volv"></span><button data-c="mute">🔇 Dempen</button></div>
      <label>Ondertitels</label><div class="inline"><select id="np-sub"><option value="">Uit</option>${subs.map((t) => `<option value="${t.id}" ${t.selected ? "selected" : ""}>${esc(trackLabel(t))}</option>`).join("")}</select>
        ${subs.length ? "" : '<span class="muted">Deze uitzending heeft geen ondertitels</span>'}</div>
      <label>Ondertitelgrootte</label><div class="inline"><button id="np-szmin">A−</button><span id="np-szv"></span><button id="np-szplus">A+</button></div>
      <label>Ondertitels loopt voor/achter</label><div class="inline"><button id="np-dlmin">− 0,5 s</button><span id="np-dlv"></span><button id="np-dlplus">+ 0,5 s</button><button id="np-dl0">Reset</button></div>
      <label>Audiospoor</label><div class="inline"><select id="np-aud">${auds.map((t) => `<option value="${t.id}" ${t.selected ? "selected" : ""}>${esc(trackLabel(t))}</option>`).join("") || "<option>Standaard</option>"}</select></div>
    </div></div>`;
}

function updateHtml(u) {
  u = u || {};
  const t = u.time ? new Date(u.time * 1000).toLocaleString("nl-NL", { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "";
  return `<div class="section"><h3>Updates</h3><div class="grid2">
    <label>Status</label><div id="upd-msg">${u.requested ? "Bijwerken aangevraagd…" : esc(u.message || "Onbekend")}${t ? ` <span class="muted">(${t})</span>` : ""}</div>
    <label></label><div class="inline"><button class="play" id="upd-now">Nu bijwerken</button><span class="muted">Stopt wat er speelt als er een nieuwe versie is.</span></div>
  </div></div>`;
}

function settingsHtml(cfg) {
  const opt = (sel) => LANGS.map(([c, n]) => `<option value="${c}" ${sel === c ? "selected" : ""}>${n}</option>`).join("");
  const sl = cfg.subtitle_languages || ["nl", "en"], al = cfg.audio_languages || ["nl", "en"];
  return `<div class="section"><h3>Standaardinstellingen voor alles wat je afspeelt</h3><div class="grid2">
    <label>Ondertitels</label><div class="inline"><label class="inline" style="color:inherit"><input type="checkbox" id="set-subon" ${cfg.subtitles_enabled !== false ? "checked" : ""}> Automatisch aanzetten als ze er zijn</label></div>
    <label>Voorkeurstaal ondertitels</label><div class="inline"><select id="set-sl1">${opt(sl[0])}</select> daarna <select id="set-sl2">${opt(sl[1])}</select></div>
    <label>Voorkeurstaal geluid</label><div class="inline"><select id="set-al1">${opt(al[0])}</select> daarna <select id="set-al2">${opt(al[1])}</select></div>
    <label>Kleur ondertitels</label><div class="inline"><select id="set-color"><option value="wit" ${cfg.subtitle_color !== "geel" ? "selected" : ""}>Wit</option><option value="geel" ${cfg.subtitle_color === "geel" ? "selected" : ""}>Geel</option></select></div>
    <label>Ondertitelgrootte</label><div class="inline"><input type="range" id="set-size" min="30" max="80" step="2" value="${cfg.subtitle_size || 46}"><span id="set-sizev">${cfg.subtitle_size || 46}</span></div>
    <label></label><div class="inline"><button class="play" id="set-save">Opslaan</button><span class="muted">Geldt vanaf de volgende film of zender.</span></div>
  </div></div>`;
}

function bindNow(st) {
  const v = $("#nowview");
  v.querySelectorAll("[data-c]").forEach((b) => b.addEventListener("click", async () => {
    await api("/api/player/command", { command: b.dataset.c }).catch((e) => toast(e.message)); pollPlayer();
  }));
  $("#np-resume")?.addEventListener("click", () => {
    const l = st.last; toast(`Starten op de tv: ${l.title}`);
    api("/api/play", { item_id: l.item_id, episode: l.episode || null, resume: true }).then(pollPlayer).catch((e) => toast(e.message, 5000));
  });
  $("#np-pc")?.addEventListener("click", () => pcPlay({ id: st.item_id }, st.episode));
  $("#np-pause")?.addEventListener("click", () => setProp("pause", !S.playing?.paused));
  $("#np-prog")?.addEventListener("click", (e) => {
    const r = e.currentTarget.getBoundingClientRect(), d = S.playing?.duration;
    if (d) setProp("time-pos", ((e.clientX - r.left) / r.width) * d);
  });
  const vol = $("#np-vol");
  vol?.addEventListener("input", () => { $("#np-volv").textContent = vol.value + "%"; });
  vol?.addEventListener("change", () => setProp("volume", +vol.value));
  $("#np-sub")?.addEventListener("change", (e) => api("/api/player/track", { type: "sub", id: e.target.value ? +e.target.value : null }).then(pollPlayer));
  $("#np-aud")?.addEventListener("change", (e) => api("/api/player/track", { type: "audio", id: +e.target.value }).then(pollPlayer));
  const sc = () => +(S.playing?.sub_scale || 1), dl = () => +(S.playing?.sub_delay || 0);
  $("#np-szmin")?.addEventListener("click", () => setProp("sub-scale", Math.round((sc() - 0.1) * 10) / 10));
  $("#np-szplus")?.addEventListener("click", () => setProp("sub-scale", Math.round((sc() + 0.1) * 10) / 10));
  $("#np-dlmin")?.addEventListener("click", () => setProp("sub-delay", dl() - 0.5));
  $("#np-dlplus")?.addEventListener("click", () => setProp("sub-delay", dl() + 0.5));
  $("#np-dl0")?.addEventListener("click", () => setProp("sub-delay", 0));
  $("#upd-now")?.addEventListener("click", async () => {
    try { const u = await api("/api/update", {}); $("#upd-msg").textContent = "Bijwerken aangevraagd…"; toast("Zoeken naar updates…"); }
    catch (e) { toast(e.message); }
  });
  $("#set-size")?.addEventListener("input", (e) => { $("#set-sizev").textContent = e.target.value; });
  $("#set-save")?.addEventListener("click", async () => {
    const body = {
      subtitles_enabled: $("#set-subon").checked,
      subtitle_languages: [...new Set([$("#set-sl1").value, $("#set-sl2").value])],
      audio_languages: [...new Set([$("#set-al1").value, $("#set-al2").value])],
      subtitle_size: +$("#set-size").value,
      subtitle_color: $("#set-color").value,
    };
    try { S.settings = await api("/api/remote/settings", body); toast("✓ Opgeslagen"); } catch (e) { toast(e.message); }
  });
  if (st.playing) { const vv = $("#np-vol"); if (vv && st.volume != null) vv.value = st.volume; }
}

function updateNow(st) {
  const p = $("#np-pause");
  if (p) p.textContent = st.paused ? "▶ Verder" : "⏸ Pauze";
  if (st.duration && $("#np-prog")) {
    $("#np-prog div").style.width = `${Math.min(100, (st.position / st.duration) * 100)}%`;
    $("#np-pos").textContent = mmss(st.position);
    $("#np-dur").textContent = `${mmss(st.duration)}  (nog ${mmss(st.duration - st.position)})`;
  }
  if ($("#np-buf")) {
    const c = Math.floor(st.cache_seconds || 0);
    $("#np-buf").textContent = st.paused ? `Gepauzeerd — ${c >= 60 ? Math.floor(c / 60) + " min" : c + " s"} bewaard` : "";
  }
  if ($("#np-epg") && st.epg?.length) {
    $("#np-epg").innerHTML = st.epg.map((e, i) => `<div class="epgnow"><span>${i ? "Straks" : "Nu"} ${new Date(e.start * 1000).toLocaleTimeString("nl-NL", { hour: "2-digit", minute: "2-digit" })}</span>${esc(e.title || "")}</div>`).join("");
  }
  const vv = $("#np-vol");
  if (vv && document.activeElement !== vv && st.volume != null) { vv.value = st.volume; $("#np-volv").textContent = Math.round(st.volume) + "%"; }
  if ($("#np-szv")) $("#np-szv").textContent = `${(+(st.sub_scale || 1)).toFixed(1)}x`;
  if ($("#np-dlv")) $("#np-dlv").textContent = `${(+(st.sub_delay || 0)).toFixed(1)} s`;
}

/* ---------- start ---------- */
async function start() {
  const who = await fetch("/api/remote/whoami").then((r) => r.json()).catch(() => ({}));
  if (!who.paired) return showPair();
  if (new URLSearchParams(location.search).get("next") === "tv") { location.href = "/tv"; return; }
  document.title = `IPTVPi – ${who.name || ""}`;
  $("#pair").classList.add("hidden"); $("#app").classList.remove("hidden");
  await loadCats(); loadItems(true); pollPlayer();
}
start();
