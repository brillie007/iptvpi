/* IPTVPi bediening, deel 2: tv-gids-overzicht en verversen van zenderlijst en gids. */
"use strict";

/* ---------- tv-gids: alle zenders met hun programma's ---------- */
const G = { day: 0, rows: [], next: 0, loading: false, from: 0, to: 0, req: 0 };
const GDAYS = [-1, 0, 1, 2, 3, 4, 5, 6];
const pxMin = () => (innerWidth < 700 ? 3 : 4);
function gDayRange(off) {
  const d = new Date(); d.setHours(0, 0, 0, 0); d.setDate(d.getDate() + off);
  const from = d.getTime() / 1000;
  return [from, from + 24 * 3600];
}
function gDayName(off) {
  if (off === 0) return "Vandaag";
  if (off === -1) return "Gisteren";
  if (off === 1) return "Morgen";
  const [f] = gDayRange(off);
  return new Date(f * 1000).toLocaleDateString("nl-NL", { weekday: "short", day: "numeric", month: "short" });
}

function gridShell() {
  const w = ((G.to - G.from) / 60) * pxMin();
  let ticks = "";
  for (let t = G.from; t < G.to; t += 1800) {
    ticks += `<span class="tgtick" style="left:${((t - G.from) / 60) * pxMin()}px">${hhmm(t)}</span>`;
  }
  $("#guideview").innerHTML = `<div class="tgtop"><div class="seasons">${GDAYS.map((o) =>
      `<button data-gday="${o}" class="${o === G.day ? "on" : ""}">${esc(gDayName(o))}</button>`).join("")}
      ${G.day === 0 ? '<button id="tg-now">⟲ Nu</button>' : ""}</div>
    <div class="muted tghint">Klik op een programma: nu bezig = kijken, nog niet begonnen = automatisch overschakelen, al geweest = terugkijken (🕘).</div></div>
    <div class="tgscroll" id="tgscroll"><div class="tgrid" style="--w:${w}px">
      <div class="tgrow tgruler"><div class="tgch"></div><div class="tgline">${ticks}</div></div>
      <div id="tgrows"></div><div id="tgmore" class="muted tgmore"></div></div></div>`;
}

function gRowHtml(r, ri) {
  const px = pxMin(), nowT = Date.now() / 1000;
  const progs = r.programs.map((p, pi) => {
    const a = Math.max(p.start, G.from), b = Math.min(p.stop, G.to);
    if (b <= a) return "";
    const cls = p.stop <= nowT ? (r.archive ? "past arc" : "past") : p.start <= nowT ? "now" : "";
    const planned = isPlanned(r.id, p.start);
    return `<div class="tgp ${cls} ${planned ? "planned" : ""}" data-r="${ri}" data-p="${pi}" style="left:${((a - G.from) / 60) * px}px;width:${Math.max(2, ((b - a) / 60) * px - 2)}px"
      title="${esc(hhmm(p.start) + "–" + hhmm(p.stop) + "  " + (p.title || ""))}"><b>${planned ? "⏰ " : ""}${esc(p.title || "")}</b><small>${hhmm(p.start)}${p.stop <= nowT && r.archive ? " · 🕘" : ""}</small></div>`;
  }).join("");
  const nowLine = nowT > G.from && nowT < G.to ? `<div class="tgnow" style="left:${((nowT - G.from) / 60) * px}px"></div>` : "";
  return `<div class="tgrow"><div class="tgch" data-r="${ri}" title="${esc(r.name)} live kijken">
      ${r.logo ? `<img src="${esc(r.logo)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.style.visibility='hidden'">` : ""}
      <span>${r.fav ? '<span class="fav">★</span> ' : ""}${esc(r.name)}</span></div>
    <div class="tgline">${progs}${nowLine}</div></div>`;
}

function gRenderRows() {
  $("#tgrows").innerHTML = G.rows.map(gRowHtml).join("");
  $("#tgmore").textContent = G.loading ? "Laden…" : G.rows.length ? (G.next == null ? "" : "Scroll voor meer zenders…")
    : "Geen zenders met gidsgegevens in deze categorie. Kies een andere categorie, of zet een extra tv-gids aan onder Nu bezig.";
}

function gScrollToNow() {
  const sc = $("#tgscroll"); if (!sc) return;
  const nowT = Date.now() / 1000;
  const t = G.day === 0 ? nowT - 30 * 60 : G.day < 0 ? G.from + 18 * 3600 : G.from + 18 * 3600;
  sc.scrollLeft = Math.max(0, ((t - G.from) / 60) * pxMin());
}

async function loadGrid(reset) {
  if (reset) {
    [G.from, G.to] = gDayRange(G.day);
    G.rows = []; G.next = 0; G.loading = false; G.req++;
    gridShell(); gScrollToNow();
  }
  if (G.loading || G.next == null) return;
  G.loading = true; gRenderRows();
  const req = G.req;
  const p = new URLSearchParams({ from: G.from, to: G.to, cursor: G.next, limit: 30 });
  if (S.cat === FAV) p.set("fav", "1");
  else if (S.cat) p.set("category", S.cat);
  else if (S.country) {
    const ids = S.cats.filter(inFilter).map((c) => c.id);
    if (ids.length) p.set("categories", ids.join(","));
  }
  if (S.q) p.set("q", S.q);
  try {
    const d = await api(`/api/guidegrid?${p}`);
    if (req !== G.req) return;
    G.rows.push(...d.rows); G.next = d.next;
  } catch (e) { if (req === G.req) toast(e.message, 5000); G.next = null; }
  if (req !== G.req) return;
  G.loading = false; gRenderRows();
  const sc = $("#tgscroll");   // scherm nog niet vol: meteen meer laden
  if (sc && G.next != null && sc.scrollHeight <= sc.clientHeight + 200) loadGrid(false);
}

function gLiveItem(r) {
  const nowT = Date.now() / 1000;
  const cur = r.programs.find((p) => p.start <= nowT && nowT < p.stop);
  return { id: r.id, name: r.name, logo: r.logo, extra: { archive: r.archive }, now: cur || null };
}

async function openProg(r, p) {
  const nowT = Date.now() / 1000;
  const item = gLiveItem(r);
  const running = p.start <= nowT && nowT < p.stop, past = p.stop <= nowT;
  const planned = isPlanned(r.id, p.start);
  const when = `${dayLabel(p.start)} · ${hhmm(p.start)}–${hhmm(p.stop)} · ${Math.round((p.stop - p.start) / 60)} min`;
  let acts;
  if (running) {
    acts = `<button class="play" id="pg-live">▶ Live kijken</button>${r.archive ? '<button id="pg-start">⟲ Vanaf het begin</button>' : ""}`;
  } else if (past) {
    acts = r.archive ? '<button class="play" id="pg-arc">🕘 Terugkijken</button>' : '<span class="muted">Al uitgezonden (deze zender heeft geen terugkijken).</span>';
  } else {
    acts = planned ? `<button id="pg-plan">✕ Niet meer overschakelen</button><span class="badge plan">⏰ gepland op ${esc(planned.targets.map((t) => tvById(t)?.name || t).join(", "))}</span>`
      : `<button class="play" id="pg-plan">⏰ Om ${hhmm(p.start)} overschakelen</button>`;
  }
  openModal(`${r.logo ? `<img class="big chlogo" src="${esc(r.logo)}" alt="" referrerpolicy="no-referrer" onerror="this.remove()">` : ""}
    <div style="flex:1;min-width:0"><h2>${esc(p.title || "Programma")}</h2>
    <div class="muted">${esc(r.name)} · ${esc(when)}</div>
    ${p.descr ? `<p>${esc(p.descr)}</p>` : ""}
    ${!past && !running ? '<p class="muted">Als het programma begint, stopt wat er op de gekozen tv\'s speelt en schakelen ze over naar deze zender. Staat een tv uit, dan wordt hij eerst aangezet.</p>' : ""}
    <div class="acts">${acts}${past && !r.archive ? "" : targetPicker()}</div>
    <div class="acts"><button id="pg-chan">📅 Hele dag van ${esc(r.name)}</button></div></div>`);
  $("#pg-live")?.addEventListener("click", () => play(item));
  $("#pg-start")?.addEventListener("click", () => { closeModal(); playFromStart(item); });
  $("#pg-chan").addEventListener("click", () => openGuide(item));
  $("#pg-arc")?.addEventListener("click", async () => {
    try {
      const d = await api(`/api/archive?id=${encodeURIComponent(r.id)}`);
      const hit = (d.programs || []).find((x) => Math.abs(x.start - p.start) < 300);
      if (!hit) { toast("Dit programma is (nog) niet terug te kijken bij je provider", 5000); return; }
      playArchive(item, hit, true);
    } catch (e) { toast(e.message, 5000); }
  });
  $("#pg-plan")?.addEventListener("click", async () => {
    try {
      if (planned) {
        await api("/api/schedules/delete", { id: planned.id });
        toast(`Gepland overschakelen geannuleerd: ${p.title}`);
      } else {
        await api("/api/schedules", { item_id: r.id, start: p.start, stop: p.stop, title: p.title, targets: S.targets });
        toast(`⏰ Om ${hhmm(p.start)} schakelt ${targetName()} naar ${r.name} (${p.title})`, 6000);
      }
      closeModal(); await loadSchedules(); if (S.kind === "guide") gRenderRows();
    } catch (e) { toast(e.message, 5000); }
  });
}

$("#guideview").addEventListener("click", (e) => {
  const day = e.target.closest("[data-gday]");
  if (day) { G.day = +day.dataset.gday; loadGrid(true); return; }
  if (e.target.closest("#tg-now")) { gScrollToNow(); return; }
  const prog = e.target.closest(".tgp");
  if (prog) { const r = G.rows[+prog.dataset.r]; openProg(r, r.programs[+prog.dataset.p]); return; }
  const ch = e.target.closest(".tgch[data-r]");
  if (ch) {
    const item = gLiveItem(G.rows[+ch.dataset.r]);
    if (item.extra.archive && item.now && Date.now() / 1000 - item.now.start > 120) openLiveChoice(item); else play(item);
  }
});
$("#guideview").addEventListener("scroll", (e) => {
  const sc = e.target;
  if (sc.id === "tgscroll" && sc.scrollTop + sc.clientHeight > sc.scrollHeight - 500) loadGrid(false);
}, true);

/* ---------- zenderlijst en gids verversen ---------- */
S.refresh = null;
async function loadRefresh() { try { S.refresh = await api("/api/refresh"); if (S.kind === "now") renderNow(); } catch { /* oude Pi */ } }
const ago = (t) => {
  if (!t) return "nog niet";
  const m = Math.round((Date.now() / 1000 - t) / 60);
  return m < 2 ? "net" : m < 90 ? `${m} min geleden` : m < 48 * 60 ? `${Math.round(m / 60)} uur geleden` : `${Math.round(m / 1440)} dagen geleden`;
};
const hoursOpts = (list, cur) => list.map((h) => `<option value="${h}" ${+cur === h ? "selected" : ""}>${h % 24 === 0 && h >= 24 ? `${h / 24} ${h === 24 ? "dag" : "dagen"}` : `${h} uur`}</option>`).join("");
function refreshHtml(r) {
  if (!r) return "";
  const errs = Object.values(r.errors || {});
  return `<section class="tvcard" id="refbox"><div class="tvhead"><b>🔄 Zenderlijst en tv-gids</b></div><div class="grid2">
    <label>Zenderlijst</label><div class="inline">opgehaald: ${esc(ago(r.last_sources))} <span class="muted">· automatisch elke</span>
      <select class="rf-src">${hoursOpts([6, 12, 24, 48, 72, 168], r.sources_hours)}</select></div>
    <label>Tv-gids</label><div class="inline">opgehaald: ${esc(ago(r.last_epg))} <span class="muted">· automatisch elke</span>
      <select class="rf-epg">${hoursOpts([2, 4, 6, 8, 12, 24], r.epg_hours)}</select></div>
    <label></label><div class="inline"><button class="play" id="rf-now" ${r.running ? "disabled" : ""}>⟳ Nu verversen</button>
      <span class="muted">${r.running ? esc(r.message || "Bezig…") : "Haalt de zenderlijst en de gids meteen opnieuw op bij je provider (duurt 1–2 minuten)."}</span></div>
    ${errs.length ? `<label></label><div class="err">${errs.map(esc).join("<br>")}</div>` : ""}
  </div></section>`;
}
async function refreshNow() {
  try {
    S.refresh = await api("/api/refresh", { now: true });
    S.refresh.running = true; S.refresh.message = "Bronnen bijwerken…"; if (S.kind === "now") renderNow(true);
    toast("Zenderlijst en gids worden opnieuw opgehaald…", 4000);
    const poll = setInterval(async () => {
      await loadRefresh();
      if (!S.refresh.running) {
        clearInterval(poll); if (S.kind === "now") renderNow(true);
        const errs = Object.values(S.refresh.errors || {});
        toast(errs.length ? `⚠ ${errs[0]}` : "✓ Zenderlijst en gids bijgewerkt", 6000);
        if (S.kind !== "now") { await loadCats(); loadItems(true); }
      }
    }, 3000);
  } catch (e) { toast(e.message, 5000); }
}
$("#nowview").addEventListener("change", async (e) => {
  if (!e.target.matches(".rf-src, .rf-epg")) return;
  const body = e.target.matches(".rf-src") ? { sources_hours: +e.target.value } : { epg_hours: +e.target.value };
  try { S.refresh = await api("/api/refresh", body); toast("✓ Opgeslagen"); } catch (err) { toast(err.message); }
});
$("#side-refresh")?.addEventListener("click", refreshNow);

start();
