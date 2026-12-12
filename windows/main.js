// IPTVPi voor Windows: toont de bediening van je IPTVPi en speelt zelf af met mpv.
// De pc meldt zich bij de Pi als tv, zodat je hem ook vanaf je telefoon kunt bedienen.
"use strict";
const { app, BrowserWindow, Menu, dialog, ipcMain, session, shell } = require("electron");
const path = require("path");
const fs = require("fs");
const os = require("os");
const crypto = require("crypto");
const { Player } = require("./player");

let autoUpdater = null;
try { ({ autoUpdater } = require("electron-updater")); } catch { /* bij ontwikkelen */ }

if (!app.requestSingleInstanceLock()) { app.quit(); process.exit(0); }

const CFG_FILE = path.join(app.getPath("userData"), "config.json");
let cfg = {};
try { cfg = JSON.parse(fs.readFileSync(CFG_FILE, "utf8")); } catch { cfg = {}; }
if (!cfg.id) cfg.id = "win-" + crypto.randomUUID();
const saveCfg = () => { try { fs.mkdirSync(path.dirname(CFG_FILE), { recursive: true }); fs.writeFileSync(CFG_FILE, JSON.stringify(cfg, null, 2)); } catch { /* niet erg */ } };
saveCfg();

const MPV = app.isPackaged ? path.join(process.resourcesPath, "mpv", "mpv.exe") : (process.env.IPTV_MPV || "mpv");
const player = new Player(MPV);
let win = null;
let settings = {};
let updateReady = null;

/* ---------- Pi-adres ---------- */
function normalize(input) {
  let s = String(input || "").trim().replace(/\/+$/, "");
  if (!s) return "";
  if (!/^https?:\/\//.test(s)) s = "http://" + s;
  try {
    const u = new URL(s);
    if (!u.port) u.port = "8091";
    return u.origin;
  } catch { return ""; }
}

function loadMain(error) {
  if (!win) return;
  if (!cfg.server || error) {
    win.loadFile(path.join(__dirname, "setup.html"), { query: { server: (cfg.server || "").replace(/^http:\/\//, "").replace(/:8091$/, ""), error: error || "" } });
  } else {
    win.loadURL(cfg.server + "/");
  }
}

ipcMain.on("info", (e) => { e.returnValue = { id: cfg.id, name: os.hostname(), version: app.getVersion() }; });
ipcMain.handle("set-server", async (_e, addr) => {
  const s = normalize(addr);
  if (!s) return { error: "Ongeldig adres" };
  try {
    const r = await fetch(s + "/api/remote/whoami", { signal: AbortSignal.timeout(6000) });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
  } catch (e) {
    return { error: `Geen IPTVPi gevonden op ${s} (${e.message}). Staat de Pi aan en zit deze pc in hetzelfde netwerk?` };
  }
  cfg.server = s;
  saveCfg();
  helloDone = false;
  loadMain();
  return { ok: true };
});
ipcMain.on("change-server", () => loadMain("change"));

/* ---------- praten met de Pi ---------- */
async function cookieHeader() {
  if (!cfg.server) return "";
  const list = await session.defaultSession.cookies.get({ url: cfg.server });
  return list.map((c) => `${c.name}=${c.value}`).join("; ");
}

async function api(p, body, timeoutMs = 20000) {
  if (!cfg.server) throw new Error("Geen Pi ingesteld");
  const r = await fetch(cfg.server + p, {
    method: body ? "POST" : "GET",
    headers: { Cookie: await cookieHeader(), "X-IPTV-Remote": "1", "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(timeoutMs),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
  return data;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let helloDone = false;

async function remoteLoop() {
  for (;;) {
    try {
      if (!cfg.server) { await sleep(3000); continue; }
      if (!helloDone) {
        const r = await api("/api/tv/hello", { id: cfg.id, name: os.hostname(), model: "Windows-pc", type: "windows", version: app.getVersion() });
        settings = r.settings || {};
        helloDone = true;
      }
      const r = await api(`/api/tv/wait?id=${encodeURIComponent(cfg.id)}&timeout=25`, null, 35000);
      for (const c of r.commands || []) handle(c).catch((e) => console.error(e));
    } catch {
      helloDone = false;
      await sleep(4000);
    }
  }
}

async function handle(c) {
  switch (c.cmd) {
    case "play":
      if (c.settings) settings = c.settings;
      await play(c.stream);
      break;
    case "settings":
      settings = c.value || settings;
      await player.applySettings(settings);
      break;
    case "name":
      break;
    case "update_app":
      checkUpdates(true);
      break;
    default:
      await player.control(c.cmd, c.value).catch(() => {});
  }
  setTimeout(report, 300);
}

/* ---------- afspelen ---------- */
async function play(stream) {
  try {
    await player.play(stream, settings);
  } catch (e) {
    dialog.showErrorBox("Afspelen mislukt", String(e.message || e));
  }
  report();
}

function saveProgress(info) {
  const st = info && info.stream;
  if (!st || st.kind === "live" || !info.duration || !info.position) return;
  api("/api/progress", { item_id: st.item_id, episode: st.episode || null, position: info.position, duration: info.duration }).catch(() => {});
}

function report() {
  if (!cfg.server || !helloDone) return;
  const st = player.status();
  if (!st.playing && lastError) st.error = lastError;
  api("/api/tv/status", { id: cfg.id, status: st }).catch(() => {});
  if (!st.playing) lastError = null;
}

let lastError = null;
player.on("started", () => { lastError = null; });
player.on("ended", (info) => {
  saveProgress(info);
  if (info.error) {
    lastError = info.error;
    const title = (info.stream && info.stream.title) || "deze stream";
    dialog.showMessageBox(win, { type: "warning", title: "Afspelen mislukt", message: `${title} kon niet worden afgespeeld.`, detail: info.error });
  }
  report();
  if (updateReady) promptUpdate();
});
player.on("replaced", saveProgress);
player.on("error", (msg) => dialog.showErrorBox("IPTVPi", msg));
let zapping = false;
player.on("zap", async (step) => {
  const st = player.stream;
  if (zapping || !st || st.kind !== "live") return;
  zapping = true;
  try {
    const nb = await api(`/api/neighbour?id=${encodeURIComponent(st.item_id)}&step=${step}`);
    if (nb && nb.id) await player.switchTo(await api("/api/pcstream", { item_id: nb.id }));
  } catch { /* geen buurzender */ }
  zapping = false;
  report();
});
setInterval(() => { if (player.playing) report(); }, 2000);
setInterval(() => {
  if (player.playing) saveProgress({ stream: player.stream, position: player.props["time-pos"], duration: player.props.duration });
}, 30000);

/* ---------- automatisch bijwerken ---------- */
function checkUpdates(manual) {
  if (!autoUpdater || !app.isPackaged) return;
  autoUpdater.checkForUpdates().then((r) => {
    if (manual && (!r || !r.updateInfo || r.updateInfo.version === app.getVersion())) {
      dialog.showMessageBox(win, { type: "info", message: `IPTVPi is al de nieuwste versie (${app.getVersion()}).` });
    }
  }).catch(() => {});
}

function promptUpdate() {
  if (!updateReady || player.playing) return;
  dialog.showMessageBox(win, {
    type: "info", buttons: ["Nu herstarten", "Later"], defaultId: 0, cancelId: 1,
    title: "IPTVPi bijgewerkt",
    message: `Versie ${updateReady} is gedownload.`,
    detail: "Herstart IPTVPi om hem te gebruiken. Doe je dat niet, dan wordt hij bij het afsluiten geïnstalleerd.",
  }).then(({ response }) => { if (response === 0) autoUpdater.quitAndInstall(true, true); });
}

if (autoUpdater) {
  autoUpdater.autoDownload = true;
  autoUpdater.autoInstallOnAppQuit = true;
  autoUpdater.on("update-downloaded", (info) => { updateReady = info.version; promptUpdate(); });
}

/* ---------- venster ---------- */
function createWindow() {
  win = new BrowserWindow({
    width: 1400, height: 900, minWidth: 360, minHeight: 500,
    backgroundColor: "#0f1115", title: "IPTVPi", autoHideMenuBar: true,
    icon: path.join(__dirname, "build", "icon.png"),
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, sandbox: false },
  });
  win.webContents.setWindowOpenHandler(({ url }) => { shell.openExternal(url); return { action: "deny" }; });
  win.webContents.on("did-fail-load", (_e, code, desc, url, isMain) => {
    if (isMain && cfg.server && url.startsWith(cfg.server) && code !== -3) loadMain(`Kan de Pi niet bereiken op ${cfg.server} (${desc}).`);
  });
  win.on("closed", () => { win = null; });
  loadMain();

  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: "IPTVPi", submenu: [
      { label: "Pi-adres wijzigen…", click: () => loadMain("change") },
      { label: "Zoeken naar updates", click: () => checkUpdates(true) },
      { type: "separator" },
      { label: `Versie ${app.getVersion()}`, enabled: false },
      { role: "quit", label: "Afsluiten" },
    ] },
    { label: "Beeld", submenu: [
      { role: "reload", label: "Vernieuwen" },
      { role: "togglefullscreen", label: "Volledig scherm" },
      { role: "zoomIn", label: "Groter" },
      { role: "zoomOut", label: "Kleiner" },
      { role: "resetZoom", label: "Normale grootte" },
      { role: "toggleDevTools", label: "Ontwikkelhulpmiddelen" },
    ] },
  ]));
}

app.on("second-instance", () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });
app.whenReady().then(() => {
  createWindow();
  remoteLoop();
  setTimeout(() => checkUpdates(false), 10000);
  setInterval(() => checkUpdates(false), 6 * 3600 * 1000);
});
app.on("window-all-closed", async () => {
  await player.stop(false).catch(() => {});
  app.quit();
});
app.on("before-quit", () => { if (player.playing) player.stop(false).catch(() => {}); });
