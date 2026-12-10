"use strict";
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const LANGS = [["nl", "Nederlands"], ["en", "Engels"], ["de", "Duits"], ["fr", "Frans"], ["es", "Spaans"],
  ["tr", "Turks"], ["ar", "Arabisch"], ["pl", "Pools"], ["", "— geen —"]];
const TYPE_LABEL = { m3u: "M3U", xtream: "XTREAM", stalker: "MAG" };
let ME = null;

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(d.error || `Fout ${r.status}`); e.status = r.status; throw e; }
  return d;
}

function fillLang(sel, val) {
  sel.innerHTML = LANGS.map(([v, l]) => `<option value="${v}" ${v === val ? "selected" : ""}>${l}</option>`).join("");
}

async function load() {
  try { ME = await api("/api/me"); }
  catch (e) { if (e.status === 401) { show("login"); return; } throw e; }
  show("dash");
  $("#d-title").textContent = ME.label || `Apparaat ${ME.device_id}`;
  $("#d-dot").classList.toggle("on", ME.online);
  const ago = ME.last_seen ? Math.round((Date.now() / 1000 - ME.last_seen) / 60) : null;
  $("#d-online").textContent = ME.online ? "Online" : ago !== null ? `Offline (laatst ${ago} min geleden)` : "Nog nooit gezien";
  $("#d-model").textContent = ME.model || "?";
  $("#d-ver").textContent = ME.app_version || "?";
  const errs = Object.values((ME.status && ME.status.sources) || {});
  $("#d-errors").textContent = errs.length ? "⚠ Fout op de tv: " + errs.join(" | ") : "";
  $("#p-count").textContent = `(${ME.playlists.length}/${ME.max_playlists})`;
  $("#p-add").classList.toggle("hidden", ME.playlists.length >= ME.max_playlists);
  $("#p-list").innerHTML = ME.playlists.length ? ME.playlists.map((p) => `
    <div class="pl"><span class="tag">${TYPE_LABEL[p.type]}</span>
      <div class="t"><div><b>${esc(p.name || TYPE_LABEL[p.type])}</b> ${p.enabled ? "" : '<span class="muted">(uit)</span>'}</div>
        <div class="muted">${esc(p.url)}${p.username ? " · " + esc(p.username) : ""}${p.mac ? " · " + esc(p.mac) : ""}</div></div>
      <button class="ghost" data-edit="${p.id}">Wijzig</button><button class="danger" data-del="${p.id}">Verwijder</button></div>`).join("")
    : `<p class="muted">Nog geen playlists. Voeg je M3U-link, Xtream-gegevens of MAG-portaal toe.</p>`;
  const s = ME.settings;
  $("#s-on").checked = !!s.subtitles_enabled;
  fillLang($("#s-lang1"), s.subtitle_languages[0] || "nl");
  fillLang($("#s-lang2"), s.subtitle_languages[1] || "");
  fillLang($("#a-lang1"), (s.audio_languages || [])[0] || "nl");
  fillLang($("#a-lang2"), (s.audio_languages || [])[1] || "");
  const sizes = [...$("#s-size").options].map((o) => +o.value);
  $("#s-size").value = sizes.reduce((a, b) => Math.abs(b - s.subtitle_size) < Math.abs(a - s.subtitle_size) ? b : a);
}

function show(which) {
  $("#login").classList.toggle("hidden", which !== "login");
  $("#dash").classList.toggle("hidden", which !== "dash");
  $("#logout").classList.toggle("hidden", which !== "dash");
}

function typeChanged() {
  const t = $("#f-type").value;
  document.querySelectorAll(".only-xtream").forEach((e) => e.classList.toggle("hidden", t !== "xtream"));
  document.querySelectorAll(".only-stalker").forEach((e) => e.classList.toggle("hidden", t !== "stalker"));
  $("#f-url-l").textContent = { m3u: "Playlist-URL (M3U/M3U8)", xtream: "Server-URL (bijv. http://server.com:8080)", stalker: "Portaal-URL (bijv. http://server.com/c/)" }[t];
}

function openForm(p) {
  $("#p-form").classList.remove("hidden");
  $("#f-id").value = p ? p.id : "";
  $("#f-type").value = p ? p.type : "m3u";
  $("#f-name").value = p?.name || "";
  $("#f-url").value = p?.url || "";
  $("#f-user").value = p?.username || "";
  $("#f-pass").value = "";
  $("#f-pass").placeholder = p ? "Leeg laten = ongewijzigd" : "";
  $("#f-mac").value = p?.mac || ME.mac || "";
  $("#f-epg").value = p?.epg_url || "";
  $("#f-enabled").checked = p ? !!p.enabled : true;
  document.querySelectorAll(".only-edit").forEach((e) => e.classList.toggle("hidden", !p));
  $("#f-err").textContent = "";
  typeChanged();
  $("#f-url").focus();
}

$("#loginform").addEventListener("submit", async (e) => {
  e.preventDefault(); $("#l-err").textContent = "";
  try { await api("/api/login", { device_id: $("#l-id").value, device_key: $("#l-key").value }); load(); }
  catch (err) { $("#l-err").textContent = err.message; }
});
$("#logout").onclick = async () => { await api("/api/logout", {}); show("login"); };
$("#p-add").onclick = () => openForm(null);
$("#f-cancel").onclick = () => $("#p-form").classList.add("hidden");
$("#f-type").onchange = typeChanged;
$("#p-list").onclick = async (e) => {
  const ed = e.target.dataset.edit, del = e.target.dataset.del;
  if (ed) openForm(ME.playlists.find((p) => p.id == ed));
  if (del && confirm("Deze playlist verwijderen?")) { await api("/api/playlists/delete", { id: +del }); load(); }
};
$("#p-form").addEventListener("submit", async (e) => {
  e.preventDefault(); $("#f-err").textContent = "";
  const body = { type: $("#f-type").value, name: $("#f-name").value, url: $("#f-url").value, username: $("#f-user").value,
    password: $("#f-pass").value, mac: $("#f-mac").value, epg_url: $("#f-epg").value, enabled: $("#f-enabled").checked };
  const id = $("#f-id").value;
  try {
    if (id) await api("/api/playlists/update", { ...body, id: +id }); else await api("/api/playlists", body);
    $("#p-form").classList.add("hidden"); load();
  } catch (err) { $("#f-err").textContent = err.message; }
});
$("#s-save").onclick = async () => {
  $("#s-err").textContent = "";
  const pick = (a, b) => [a, b].filter((x, i, arr) => x && arr.indexOf(x) === i);
  try {
    await api("/api/settings", { subtitles_enabled: $("#s-on").checked,
      subtitle_languages: pick($("#s-lang1").value, $("#s-lang2").value),
      audio_languages: pick($("#a-lang1").value, $("#a-lang2").value), subtitle_size: +$("#s-size").value });
    $("#s-err").style.color = "var(--good)"; $("#s-err").textContent = "Opgeslagen ✓";
    setTimeout(() => { $("#s-err").textContent = ""; $("#s-err").style.color = ""; }, 2500);
  } catch (err) { $("#s-err").textContent = err.message; }
};
$("#refresh").onclick = async () => { await api("/api/refresh", {}); $("#refresh").textContent = "Verzoek verstuurd ✓"; };
load();
setInterval(() => { if (!$("#dash").classList.contains("hidden") && $("#p-form").classList.contains("hidden")) load(); }, 30000);
