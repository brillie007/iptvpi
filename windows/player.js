// Stuurt mpv aan (afspelen, pauze, sporen, volume) en houdt bij wat er speelt.
// Gebruikt de JSON-IPC van mpv: op Windows een named pipe, elders een unix-socket.
"use strict";
const { spawn } = require("child_process");
const net = require("net");
const path = require("path");
const os = require("os");
const { EventEmitter } = require("events");

const LANG_ALIASES = {
  nl: ["nl", "nld", "dut", "dutch", "nederlands"],
  en: ["en", "eng", "english"],
  de: ["de", "deu", "ger", "german"],
  fr: ["fr", "fra", "fre", "french"],
  es: ["es", "spa", "spanish"],
  tr: ["tr", "tur", "turkish"],
  ar: ["ar", "ara", "arabic"],
  pl: ["pl", "pol", "polish"],
};
const langs = (codes) => [...new Set((codes || []).flatMap((c) => LANG_ALIASES[String(c).toLowerCase()] || [String(c).toLowerCase()]))].join(",");

/** Begrijpelijke uitleg bij een mislukte stream (uit de mpv-log). */
function explain(log, fileError) {
  const lines = String(log || "").split(/\r?\n/);
  const http = lines.map((l) => l.match(/HTTP error (\d{3})|Server returned (\d{3})|(\d{3}) (?:Forbidden|Unauthorized|Not Found)/i)).find(Boolean);
  const code = http ? +(http[1] || http[2] || http[3]) : null;
  const why = {
    401: "de provider weigert de stream (inloggegevens niet geaccepteerd)",
    403: "de provider weigert de stream: vaak zijn alle verbindingen van je abonnement al in gebruik, of is dit apparaat geblokkeerd",
    404: "deze stream bestaat niet (meer) bij de provider",
    429: "te veel verbindingen tegelijk bij de provider",
    458: "te veel verbindingen tegelijk: alle streams van je abonnement zijn in gebruik",
    509: "te veel verbindingen tegelijk: alle streams van je abonnement zijn in gebruik",
  };
  if (code) return `Fout ${code}: ${why[code] || (code >= 500 ? "storing bij de provider" : "de provider weigert de stream")}.`;
  const err = lines.filter((l) => /\[(e|f)\]|error|failed|refused|timed out|could not/i.test(l) && !/sub|font|ass|lua|vulkan|d3d11|hwdec|vaapi|cuda/i.test(l))
    .map((l) => l.replace(/^\s*\[[^\]]*\]\s*(\[[^\]]*\]\s*)?/, "").trim()).filter(Boolean);
  if (err.length) return err.slice(-3).join("\n");
  return fileError ? `mpv meldt: ${fileError}` : "";
}

const OBSERVE = ["pause", "time-pos", "duration", "volume", "track-list", "sub-scale", "sub-delay", "paused-for-cache", "mute"];

/** mpv-argumenten voor een stream + de instellingen van deze pc. */
function buildArgs(stream, settings, ipcPath) {
  const s = settings || {};
  const a = [
    `--input-ipc-server=${ipcPath}`,
    `--title=${stream.title || "IPTVPi"} — IPTVPi`,
    `--slang=${langs(s.subtitle_languages || ["nl", "en"])}`,
    `--alang=${langs(s.audio_languages || ["nl", "en"])}`,
    `--sid=${s.subtitles_enabled === false ? "no" : "auto"}`,
    `--sub-font-size=${parseInt(s.subtitle_size || 46, 10)}`,
    `--sub-color=${s.subtitle_color === "geel" ? "#FFFFEE00" : "#FFFFFFFF"}`,
  ];
  if (stream.user_agent) a.push(`--user-agent=${stream.user_agent}`);
  const hdrs = Object.entries(stream.headers || {}).filter(([k]) => k.toLowerCase() !== "user-agent").map(([k, v]) => `${k}: ${v}`);
  if (hdrs.length) a.push("--http-header-fields=" + hdrs.map((h) => h.replace(/,/g, "\\,")).join(","));
  for (const sub of stream.subtitles || []) if (/^https?:/.test(sub)) a.push(`--sub-file=${sub}`);
  if (stream.kind !== "live" && stream.resume > 30) a.push(`--start=${Math.floor(stream.resume - 5)}`);
  a.push("--", stream.url);
  return a;
}
const LOG_FILE = path.join(os.tmpdir(), "iptvpi-mpv.log");

class Player extends EventEmitter {
  constructor(mpvPath) {
    super();
    this.mpvPath = mpvPath;
    this.proc = null;
    this.sock = null;
    this.stream = null;
    this.props = {};
    this.reqId = 0;
    this.pending = new Map();
    this.buf = "";
  }

  get playing() { return !!this.proc; }

  ipcPath() {
    return process.platform === "win32"
      ? `\\\\.\\pipe\\iptvpi-mpv-${process.pid}`
      : path.join(os.tmpdir(), `iptvpi-mpv-${process.pid}.sock`);
  }

  /** Nieuwe stream starten (een lopende stream stopt eerst). */
  async play(stream, settings) {
    await this.stop(true);
    this.stream = stream;
    this.props = {};
    const ipc = this.ipcPath();
    try { require("fs").unlinkSync(LOG_FILE); } catch { /* geen oude log */ }
    const args = buildArgs(stream, settings, ipc);
    args.splice(1, 0, `--log-file=${LOG_FILE}`);
    const proc = spawn(this.mpvPath, args, { stdio: "ignore", windowsHide: false });
    this.proc = proc;
    this.started = Date.now();
    this.fileError = null;
    this.gotVideo = false;
    proc.on("error", (e) => { this.emit("error", `mpv kon niet starten: ${e.message}`); this._ended(proc); });
    proc.on("exit", () => this._ended(proc));
    await this._connect(ipc, proc);
    this.emit("started", stream);
  }

  _ended(proc) {
    if (this.proc !== proc) return;
    const last = { stream: this.stream, position: this.props["time-pos"], duration: this.props.duration };
    // Meteen weer dicht, of mpv meldt een fout: uitleg uit de log halen
    if (this.fileError || (!this.gotVideo && Date.now() - this.started < 20000)) {
      let log = "";
      try { log = require("fs").readFileSync(LOG_FILE, "utf8"); } catch { /* geen log */ }
      const why = explain(log, this.fileError);
      if (why || this.fileError) last.error = why || "De stream kon niet worden geopend.";
    }
    this.proc = null;
    if (this.sock) { this.sock.destroy(); this.sock = null; }
    for (const p of this.pending.values()) p.reject(new Error("mpv gestopt"));
    this.pending.clear();
    this.emit("ended", last);
  }

  async _connect(ipc, proc) {
    for (let i = 0; i < 60 && this.proc === proc; i++) {
      try {
        await new Promise((resolve, reject) => {
          const s = net.connect(ipc);
          s.once("connect", () => { this.sock = s; resolve(); });
          s.once("error", reject);
        });
        break;
      } catch { await new Promise((r) => setTimeout(r, 100)); }
    }
    if (!this.sock) return;
    this.sock.setEncoding("utf8");
    this.sock.on("data", (d) => this._data(d));
    this.sock.on("error", () => {});
    OBSERVE.forEach((name, i) => this._send(["observe_property", i + 1, name]).catch(() => {}));
  }

  _data(chunk) {
    this.buf += chunk;
    let i;
    while ((i = this.buf.indexOf("\n")) >= 0) {
      const line = this.buf.slice(0, i).trim();
      this.buf = this.buf.slice(i + 1);
      if (!line) continue;
      let msg;
      try { msg = JSON.parse(line); } catch { continue; }
      if (msg.request_id && this.pending.has(msg.request_id)) {
        const p = this.pending.get(msg.request_id);
        this.pending.delete(msg.request_id);
        if (msg.error && msg.error !== "success") p.reject(new Error(msg.error)); else p.resolve(msg.data);
      } else if (msg.event === "property-change") {
        this.props[msg.name] = msg.data;
        if (msg.name === "time-pos" && msg.data > 0) this.gotVideo = true;
      } else if (msg.event === "end-file" && msg.reason === "error") {
        this.fileError = msg.file_error || "laden mislukt";
      } else if (msg.event === "client-message" && Array.isArray(msg.args)) {
        if (msg.args[0] === "zap") this.emit("zap", msg.args[1] === "prev" ? -1 : 1);
      }
    }
  }

  _send(command) {
    if (!this.sock) return Promise.reject(new Error("Er speelt niets"));
    const id = ++this.reqId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.sock.write(JSON.stringify({ command, request_id: id }) + "\n");
      setTimeout(() => { if (this.pending.delete(id)) reject(new Error("Geen antwoord van mpv")); }, 5000);
    });
  }

  async stop(silent) {
    const proc = this.proc;
    if (!proc) return;
    if (silent) this.proc = null; // geen 'ended' voor een stream die we zelf vervangen
    try { await this._send(["quit"]); } catch { /* al weg */ }
    await new Promise((r) => { if (proc.exitCode !== null) r(); else { proc.once("exit", r); setTimeout(r, 1500); } });
    try { proc.kill(); } catch { /* al weg */ }
    if (silent) {
      if (this.sock) { this.sock.destroy(); this.sock = null; }
      this.emit("replaced", { stream: this.stream, position: this.props["time-pos"], duration: this.props.duration });
    }
  }

  /** Zelfde mpv-venster, andere zender (zappen). */
  async switchTo(stream) {
    if (!this.sock) return;
    await this._send(["set_property", "user-agent", stream.user_agent || ""]).catch(() => {});
    const hdrs = Object.entries(stream.headers || {}).filter(([k]) => k.toLowerCase() !== "user-agent").map(([k, v]) => `${k}: ${v}`);
    await this._send(["set_property", "http-header-fields", hdrs]).catch(() => {});
    await this._send(["set_property", "title", `${stream.title || "IPTVPi"} — IPTVPi`]).catch(() => {});
    await this._send(["loadfile", stream.url, "replace"]);
    this.stream = stream;
    this.props["time-pos"] = 0;
    await this._send(["show-text", [stream.number, stream.title].filter(Boolean).join("  "), 3000]).catch(() => {});
  }

  /** Opdracht vanaf de webinterface of telefoon. */
  async control(action, value) {
    const num = (v) => (typeof v === "number" ? v : parseFloat(v));
    switch (action) {
      case "pause": return this._send(["cycle", "pause"]);
      case "set_pause": return this._send(["set_property", "pause", value === true || value === "true"]);
      case "stop": return this.stop(false);
      case "seek": return this._send(["seek", num(value), "absolute"]);
      case "seek_fwd": return this._send(["seek", 30]);
      case "seek_back": return this._send(["seek", -10]);
      case "volume": return this._send(["set_property", "volume", num(value)]);
      case "vol_up": return this._send(["add", "volume", 5]);
      case "vol_down": return this._send(["add", "volume", -5]);
      case "mute": return this._send(["cycle", "mute"]);
      case "sub": return this._send(["set_property", "sid", value == null || value === "" ? "no" : num(value)]);
      case "audio": return this._send(["set_property", "aid", num(value)]);
      case "sub_scale": return this._send(["set_property", "sub-scale", num(value)]);
      case "sub_delay": return this._send(["set_property", "sub-delay", num(value)]);
      case "zap_next": this.emit("zap", 1); return null;
      case "zap_prev": this.emit("zap", -1); return null;
      default: return null;
    }
  }

  /** Ondertitelinstellingen tijdens het kijken aanpassen. */
  async applySettings(s) {
    if (!this.sock || !s) return;
    const set = (k, v) => this._send(["set_property", k, v]).catch(() => {});
    await set("sub-color", s.subtitle_color === "geel" ? "#FFFFEE00" : "#FFFFFFFF");
    await set("sub-font-size", parseInt(s.subtitle_size || 46, 10));
    await set("slang", langs(s.subtitle_languages || ["nl", "en"]).split(","));
    await set("alang", langs(s.audio_languages || ["nl", "en"]).split(","));
    if (s.subtitles_enabled === false) await set("sid", "no");
  }

  /** Status in hetzelfde formaat als de Pi en de Android-app. */
  status() {
    if (!this.proc || !this.stream) return { playing: false };
    const p = this.props;
    const st = this.stream;
    const live = st.kind === "live";
    const tracks = (p["track-list"] || []).filter((t) => t.type === "sub" || t.type === "audio")
      .map((t) => ({ id: t.id, type: t.type, lang: t.lang || null, title: t.title || null, selected: !!t.selected }));
    return {
      playing: true, title: st.title, kind: st.kind, item_id: st.item_id, episode: st.episode || null, logo: st.logo || null,
      position: p["time-pos"] || 0, duration: live ? null : (p.duration || null), paused: !!p.pause,
      buffering: !!p["paused-for-cache"], volume: p.volume != null ? Math.round(p.volume) : null,
      sub_scale: p["sub-scale"] ?? 1, sub_delay: p["sub-delay"] ?? 0, tracks,
    };
  }
}

module.exports = { Player, buildArgs, langs, explain };
