/* Vyasa island. Talks to the local API like the face does: /ws for live events, POST for actions.
   Everything is built with DOM calls and text nodes; nothing from the server is ever parsed as HTML. */
"use strict";

const S = {
  state: "idle", paused: false, open: false, view: "home", glance: null, voices: null, safety: null,
  activity: "", app: "", steps: [], turnStart: 0, turnEnd: 0, approval: null, preview: null, fileTab: "new",
  lastSay: "", lastHeard: "", levels: new Array(16).fill(0), wake: { score: 0, threshold: 0.5 },
  history: null, q: "", autopilot: null, connected: false, greeted: false, glanceIdx: 0, draft: "",
};
const $ = (id) => document.getElementById(id);
const NS = "http://www.w3.org/2000/svg";

/* ---------- tiny DOM helpers ---------- */
function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") e.className = v;
    else if (k === "style") e.setAttribute("style", v);
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined && k !== false) e.append(k instanceof Node ? k : String(k));
  return e;
}
const ICONS = {
  home: "M3 10.5 12 3l9 7.5V21h-6v-6H9v6H3z", list: "M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01",
  grid: "M3 3h7v7H3zM14 3h7v7h-7zM14 14h7v7h-7zM3 14h7v7H3z", plane: "M22 2 11 13M22 2l-7 20-4-9-9-4z",
  power: "M18.36 6.64a9 9 0 1 1-12.73 0M12 2v10",
  mic: "M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3zM19 10v2a7 7 0 0 1-14 0v-2M12 19v3",
  up: "M12 19V5M5 12l7-7 7 7", x: "M18 6 6 18M6 6l12 12", check: "M20 6 9 17l-5-5",
  search: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.3-4.3", term: "M4 17l6-6-6-6M12 19h8",
  file: "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zM14 2v6h6",
  folder: "M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z",
  globe: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM2 12h20M12 2a15 15 0 0 1 0 20 15 15 0 0 1 0-20",
  clock: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM12 6v6l4 2",
  eye: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  note: "M4 4h16v16H4zM8 9h8M8 13h8M8 17h5", app: "M4 4h16v16H4zM4 9h16",
  music: "M9 18V5l12-2v13M9 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0zM21 16a3 3 0 1 1-6 0 3 3 0 0 1 6 0z",
  brain: "M9 3h6v3H9zM4 9h16v11H4zM9 13h6", ram: "M3 7h18v10H3zM7 7v10M11 7v10M15 7v10",
  key: "M2 8h20v10H2zM6 12h.01M10 12h.01M14 12h.01M18 12h.01M7 15h10",
  spark: "M12 3l2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5z",
  target: "M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20zM12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
  battery: "M2 7h16v10H2zM22 11v2", shield: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z",
  trash: "M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6", window: "M3 4h18v16H3zM3 9h18M7 6.5h.01",
};
function icon(name) {
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor");
  s.setAttribute("stroke-width", "2.2"); s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round");
  const p = document.createElementNS(NS, "path"); p.setAttribute("d", ICONS[name] || ICONS.spark); s.append(p);
  return s;
}
function hex(cls) {
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", "0 0 30 30"); s.setAttribute("class", "hex " + (cls || ""));
  const r = 4.6, centres = [[15, 15], [15, 6.6], [15, 23.4], [7.7, 10.8], [22.3, 10.8], [7.7, 19.2], [22.3, 19.2]];
  centres.forEach(([cx, cy], i) => {
    const pts = [0, 1, 2, 3, 4, 5].map((k) => { const a = Math.PI / 3 * k + Math.PI / 6;
      return (cx + r * Math.cos(a)).toFixed(1) + "," + (cy + r * Math.sin(a)).toFixed(1); }).join(" ");
    const p = document.createElementNS(NS, "polygon"); p.setAttribute("points", pts);
    p.setAttribute("opacity", i ? String(0.55 + 0.06 * i) : "1"); s.append(p);
  });
  return s;
}
function wave() {
  const w = el("div", { class: "wave", "data-wave": "1" });
  S.levels.forEach((v) => w.append(el("b", { style: `height:${4 + Math.round(v * 18)}px` })));
  return w;
}
function updateWaves() {
  document.querySelectorAll("[data-wave]").forEach((w) => {
    [...w.children].forEach((b, i) => { b.style.height = (4 + Math.round(S.levels[i] * 18)) + "px"; });
  });
}
const clock = (ms) => { const t = Math.max(0, Math.round(ms / 1000)); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`; };
const title = (s) => (s || "").replace(/\b\w/g, (c) => c.toUpperCase());

/* ---------- what each tool looks like ---------- */
const KINDS = {
  apps: ["app", "#3aa0ff"], commands: ["term", "#c9d1ff"], files: ["file", "#ffd36b"], screen: ["eye", "#9ff0c4"],
  web: ["globe", "#7fc8ff"], timers: ["clock", "#ff9d9d"], notes: ["note", "#ffd36b"], voice: ["music", "#5BE49B"],
  other: ["spark", "#5BE49B"], answered: ["spark", "#5BE49B"],
};
const TOOL_KIND = {
  open_app: "apps", close_app: "apps", switch_to: "apps", window: "apps", end_app: "apps", click: "apps",
  type_text: "apps", press_keys: "apps", scroll: "apps", list_controls: "apps", run_command: "commands",
  write_file: "files", delete_file: "files", move_file: "files", copy_file: "files", rename_file: "files",
  create_folder: "files", open_file: "files", list_folder: "files", find_file: "files", open_folder: "files",
  read_screen: "screen", explain_screen: "screen", list_windows: "screen", browse: "web", read_page: "web",
  open_url: "web", web_search: "web", set_timer: "timers", add_note: "notes", add_todo: "notes",
  list_todos: "notes", complete_todo: "notes", switch_voice: "voice", list_voices: "voice",
};
function label(tool, a) {
  a = a || {};
  const n = (x) => (x || "").toString().split(/[\\/]/).pop();
  switch (tool) {
    case "open_app": return `Opening ${title(a.name || "an app")}`;
    case "close_app": return `Closing ${title(a.name || "an app")}`;
    case "open_folder": return `Opening ${n(a.folder || a.name) || "a folder"}`;
    case "open_url": case "browse": return `Opening ${a.url || "a page"}`;
    case "web_search": return `Searching “${a.query || ""}”`;
    case "run_command": return `Running ${a.command || "a command"}`;
    case "write_file": return `Writing ${n(a.path || a.name) || "a file"}`;
    case "delete_file": return `Deleting ${n(a.path)}`;
    case "type_text": return "Typing";
    case "click": return `Clicking ${a.target || ""}`;
    case "press_keys": return `Pressing ${(a.keys || "").toUpperCase()}`;
    case "switch_to": return `Switching to ${title(a.name || "")}`;
    case "read_screen": case "explain_screen": return "Reading your screen";
    case "set_timer": return "Setting a timer";
    case "switch_voice": return `Switching to ${title(a.voice || "")}`;
    default: return title((tool || "").replace(/_/g, " "));
  }
}
const kindOf = (tool) => TOOL_KIND[tool] || "other";

/* ---------- API ---------- */
async function api(path, method, body) {
  const opt = { method: method || "GET", headers: {} };
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const r = await fetch(path, opt);
  let data = null;
  try { data = await r.json(); } catch (_) { data = null; }
  if (!r.ok) throw Object.assign(new Error((data && data.error) || r.statusText), { status: r.status, data });
  return data;
}
async function refreshGlance() {
  try { S.glance = await api("/api/island/glance"); S.paused = S.glance.paused; } catch (_) { /* offline: keep last */ }
  render();
}
async function send(text) {
  text = (text || "").trim();
  if (!text) return;
  S.draft = "";
  S.lastHeard = text; startTurn();
  try { await api("/command", "POST", { text }); }
  catch (e) { S.lastSay = e.status === 409 ? "I'm still on the last request. One moment." : "I couldn't send that."; }
  render();
}
function startTurn() { S.steps = []; S.turnStart = Date.now(); S.turnEnd = 0; S.lastSay = ""; }

/* ---------- live events ---------- */
function connect() {
  const ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onopen = () => { S.connected = true; refreshGlance(); };
  ws.onclose = () => { S.connected = false; render(); setTimeout(connect, 1500); };
  ws.onmessage = (m) => { try { onEvent(JSON.parse(m.data)); } catch (_) { /* ignore a bad frame */ } };
}
function onEvent(e) {
  switch (e.type) {
    case "state": {
      const prev = S.state; S.state = e.state; S.paused = e.state === "muted";
      if (e.state === "listening" && (prev === "idle" || !S.turnStart)) startTurn();
      if (e.state === "idle" && S.turnStart && !S.turnEnd) S.turnEnd = Date.now();
      if (e.state === "idle" || e.state === "muted") S.levels.fill(0);
      break;
    }
    case "heard": S.lastHeard = e.text || ""; if (!S.turnStart || S.turnEnd) startTurn(); break;
    case "say":
      if (S.skipSay) { S.skipSay = false; break; }            // the approval question: the card already shows it
      S.lastSay = S.lastSay && S.state === "speaking" && !S.sayDone ? S.lastSay + " " + e.text : e.text;
      S.sayDone = false; break;
    case "action": {
      const last = S.steps[S.steps.length - 1];
      if (e.status === "checking") {
        S.steps.push({ tool: e.tool, label: label(e.tool, e.args), status: "running", app: e.app, autopilot: e.autopilot });
        S.activity = label(e.tool, e.args); S.app = e.tool;
      } else if (last && last.tool === e.tool) {
        last.status = e.status === "unverified" ? "unverified" : "succeeded"; last.say = e.result || "";
        if (e.result) last.label = e.result;
        S.sayDone = true;                                      // the result is spoken next, as a new reply
      }
      break;
    }
    case "turn":
      S.steps = (e.steps || []).map((s) => ({ ...s, label: s.say || label(s.tool, {}) }));
      S.turnEnd = Date.now();
      if (S.view === "history" && S.open) loadHistory();
      break;
    case "approval":
      if (e.status === "pending") { S.approval = { ...e, _at: Date.now() }; S.skipSay = true; S.preview = null; S.fileTab = "new"; loadPreview(e.id); }
      else if (S.approval && (!e.id || e.id === S.approval.id)) { S.approval = null; S.preview = null; }
      break;
    case "level": {
      const v = Math.max(0, Math.min(1, Number(e.level) || 0));
      S.levels.push(v * (0.6 + Math.random() * 0.4)); S.levels.shift(); updateWaves(); return;
    }
    case "wake_score": S.wake = { score: e.score, threshold: e.threshold }; updateMeter(); return;
    case "voice": refreshGlance(); if (S.view === "library") loadVoices(); break;
    case "autopilot": if (S.view === "autopilot") loadAutopilot(); break;
    default: return;
  }
  render();
}
async function loadPreview(id) {
  try { S.preview = await api(`/api/island/approvals/${encodeURIComponent(id)}/preview`); } catch (_) { S.preview = null; }
  if (S.preview && S.preview.file && !S.open) openPanel("home");   // a file change is easier to judge when you can see it
  render();
}
async function decide(ok) {
  if (!S.approval) return;
  try { await api(`/approvals/${encodeURIComponent(S.approval.id)}`, "POST", { decision: ok ? "approve" : "deny" }); }
  catch (e) { S.lastSay = e.message; }
  render();
}
async function loadHistory() {
  try { S.history = await api(`/api/island/history?q=${encodeURIComponent(S.q)}`); } catch (_) { S.history = { items: [], counts: {} }; }
  render();
}
async function loadVoices() {
  try { S.voices = await api("/api/island/voices"); } catch (_) { S.voices = null; }
  try { S.safety = await api("/safety"); } catch (_) { /* optional */ }
  render();
}
async function loadAutopilot() {
  try { S.autopilot = (await api("/api/island/autopilot")).apps; } catch (_) { S.autopilot = []; }
  render();
}

/* ---------- closed island ---------- */
function glanceItems() {
  const g = S.glance; if (!g) return [[el("span", { class: "mut" }, S.connected ? "Starting…" : "Connecting…")]];
  const items = [];
  const m = g.models || {};
  items.push([el("span", { class: m.ok === false ? "red" : "mut" }, m.ok === false ? "Brain offline" : `${title(String(m.agent || "local model").replace("-", " "))} ready`),
    el("span", { class: "sep" }, "·"), el("span", null, `${(g.system || {}).ram_free_gb ?? "?"} GB`), el("span", { class: "mut" }, "RAM free")]);
  const v = g.voice || {};
  if (v.wake && v.wake.available) items.push([el("span", { class: "mut" }, `Say “${v.wake.phrase}”`), el("span", { class: "sep" }, "·"), el("span", { class: "mut" }, String(g.ptt_hotkey || "").toUpperCase())]);
  else items.push([el("span", { class: "mut" }, v.mode === "text" ? "Type a command" : `Press ${String(g.ptt_hotkey || "Ctrl+Space").toUpperCase()}`)]);
  const b = (g.system || {}).battery;
  if (b) items.push([el("span", null, `${b.percent}%`), el("span", { class: "mut" }, b.charging ? "Charging" : "Battery")]);
  if (g.memory_pending) items.push([el("span", { class: "amb" }, `${g.memory_pending} memor${g.memory_pending === 1 ? "y" : "ies"} to review`)]);
  return items;
}
/* The closed island's content and its "kind": a new kind cross-fades in, the same kind updates in place. */
function closedView() {
  const nodes = []; let kind = "glance";
  const c = { append: (...k) => nodes.push(...k.flat().filter((x) => x !== null && x !== undefined && x !== false)) };
  const busy = ["thinking", "acting"].includes(S.state);
  const elapsed = clock((S.turnEnd || Date.now()) - (S.turnStart || Date.now()));
  if (!S.connected) {
    kind = "offline"; c.append(hex("dim"), el("span", { class: "mut" }, "Vyasa isn't running"));
  } else if (S.paused) {
    kind = "paused"; c.append(hex("red"), el("span", { class: "red" }, "Paused"), el("span", { class: "mut" }, "· kill switch on"));
  } else if (S.approval) {
    const left = approvalLeft(); kind = "needs";
    c.append(hex("amb pulse"), el("span", { class: "amb txt" }, "Needs you · say “confirm” or tap"), el("span", { class: "mut tab" }, clock(left * 1000)));
  } else if (S.state === "listening") {
    const ph = S.glance && S.glance.voice && S.glance.voice.wake ? S.glance.voice.wake.phrase : "";
    kind = "listening"; c.append(hex("pulse"), el("span", null, "Listening…"), wave(), ph ? el("span", { class: "mut" }, `“${ph}” heard`) : null);
  } else if (S.state === "speaking") {
    kind = "speaking"; c.append(hex(), el("span", null, "Speaking"), wave(), S.lastSay ? el("span", { class: "mut txt" }, `“${S.lastSay}”`) : null);
  } else if (S.state === "acting" && S.steps.length) {
    const [ic, col] = KINDS[kindOf(S.app)] || KINDS.other; kind = "acting";
    const dots = el("div", { class: "dots" }, S.steps.slice(-6).map((s, i, arr) => el("i", {
      class: i === arr.length - 1 && s.status === "running" ? "c" : ["failed", "refused"].includes(s.status) ? "x" : "d" })));
    c.append(el("span", { class: "appico", style: `background:${col}` }, icon(ic)), el("span", { class: "txt" }, S.activity || "Working"), dots, el("span", { class: "mut tab" }, elapsed));
  } else if (busy) {
    kind = "thinking"; c.append(hex("spin"), el("span", null, "Thinking…"), el("span", { class: "mut tab" }, elapsed));
  } else if (S.turnEnd && Date.now() - S.turnEnd < 6000 && S.steps.length) {
    const bad = S.steps.some((s) => ["failed", "refused", "declined", "cancelled"].includes(s.status)); kind = "done";
    c.append(hex(bad ? "amb" : ""), el("span", { class: bad ? "amb" : "grn" }, bad ? "Didn't finish" : "Done"), el("span", { class: "mut txt" }, S.steps[S.steps.length - 1].label || ""));
  } else if (!S.greeted) {
    kind = "hello"; c.append(hex(), el("span", null, "Hi, I'm "), el("span", { class: "word" }, "VYA", el("span", null, "S"), "A"));
  } else {
    const items = glanceItems(); kind = "glance-" + (S.glanceIdx % items.length);
    c.append(hex(S.glance && S.glance.models && S.glance.models.ok === false ? "dim" : ""), ...items[S.glanceIdx % items.length]);
  }
  return [kind, nodes];
}

/* ---------- open panel ---------- */
function approvalLeft() {
  const a = S.approval; if (!a) return 0;
  return Math.max(0, (a.expires_in || 0) - Math.round((Date.now() - (a._at || Date.now())) / 1000));
}
function tickCountdown() {
  document.querySelectorAll("[data-left]").forEach((n) => { n.textContent = `expires in ${clock(approvalLeft() * 1000)}`; });
}
function header(extra) {
  const g = S.glance || {};
  return el("div", { class: "head" }, hex(S.approval ? "amb" : S.paused ? "red" : ""),
    el("span", { class: "word" }, "VYA", el("span", null, "S"), "A"), el("span", { class: "sep" }, "•"),
    extra || el("span", { class: "mut" }, `${g.greeting || "Hello"}${g.address ? ", " + g.address : ""}`),
    el("button", { class: "x", title: "Close", onclick: () => closePanel() }, icon("x")));
}
function glanceTiles() {
  const g = S.glance || {}, m = g.models || {}, sys = g.system || {}, v = g.voice || {};
  const tile = (ic, cls, big, small) => el("div", { class: "gl" }, el("div", { class: "ic " + cls }, icon(ic)), el("div", null, el("b", null, big), el("small", null, small)));
  return el("div", { class: "glance" },
    tile("brain", m.ok === false ? "red" : "", m.ok === false ? "Offline" : "Ready", `${m.agent || "?"} + ${m.router || "?"}, local`),
    tile("ram", "", `${sys.ram_free_gb ?? "?"} GB`, "RAM free"),
    v.mode === "voice" ? tile("music", "", title(v.preset || ""), `voice · ${v.voice || ""}`) : tile("key", "amb", "Typing", "voice is off in this mode"),
    sys.battery ? tile("battery", sys.battery.percent < 20 ? "amb" : "", `${sys.battery.percent}%`, sys.battery.charging ? "Charging" : "Battery") : null);
}
function stepsCard() {
  if (!S.steps.length) return null;
  return el("div", { class: "card" }, S.steps.map((s) => {
    const mark = s.status === "running" ? el("span", { class: "wait run" })
      : ["failed", "refused", "cancelled"].includes(s.status) ? el("span", { class: "bad" }, icon("x"))
      : s.status === "declined" ? el("span", { class: "pend" }) : el("span", { class: "ok" }, icon("check"));
    return el("div", { class: "step" }, mark, el("span", { class: "t" }, s.label || label(s.tool, {})),
      s.autopilot ? el("span", { class: "tag g" }, "AUTOPILOT") : null,
      s.status === "unverified" ? el("span", { class: "tag a" }, "NOT CONFIRMED") : null,
      s.status === "declined" ? el("span", { class: "tag a" }, "YOU SAID NO") : null);
  }));
}
function approvalCard() {
  const a = S.approval; if (!a) return null;
  const p = S.preview || {};
  const left = approvalLeft();
  let titleText = "Needs your OK", ic = "shield", col = "#c9d1ff", yes = "Approve", body = [el("div", { class: "black code" }, a.prompt || "")];
  if (p.file) {
    const f = p.file; ic = "file"; col = "#ffd36b"; yes = "Apply";
    titleText = f.exists ? `Change ${f.name}` : `Write ${f.name}`;
    const tabs = f.exists ? el("div", { class: "seg" },
      el("button", { class: S.fileTab === "old" ? "on" : "", onclick: () => { S.fileTab = "old"; render(); } }, "Old"),
      el("button", { class: S.fileTab === "new" ? "on" : "", onclick: () => { S.fileTab = "new"; render(); } }, "New")) : null;
    body = [el("div", { class: "mut", style: "font-size:12.5px;margin-top:6px" }, `${f.folder} · ${f.mode === "append" ? "adds to the end" : f.exists ? "replaces the text (the old text is kept in data/file-backups)" : "new file"}`),
      tabs, el("div", { class: "sheet code" + (S.fileTab === "old" && f.exists ? " old" : "") }, S.fileTab === "old" && f.exists ? (f.old || "(empty)") : f.new),
      f.cut ? el("div", { class: "note" }, "Only the start is shown.") : null];
  } else if (p.delete) {
    ic = "trash"; col = "#ff9d9d"; yes = "Move to Recycle Bin"; titleText = "Delete";
    body = [el("div", { class: "card", style: "display:flex;gap:10px;align-items:center" }, el("span", { class: "red" }, icon("x")),
      el("span", { style: "font-weight:600;font-size:13.5px" }, `Move ${p.delete.name} to the Recycle Bin`), el("span", { class: "tag r", style: "margin-left:auto" }, "DELETE"))];
  } else if (p.command) {
    ic = "term"; titleText = "Run a command"; yes = "Run";
    body = [el("div", { class: "black" }, el("code", { class: "grn" }, p.command.command), "\n", el("code", { class: "mut" }, p.command.folder ? `in ${p.command.folder}` : ""))];
  }
  return el("div", { class: "card ask" },
    el("div", { class: "top" }, el("span", { class: "appico", style: `background:${col}` }, icon(ic)), el("span", null, titleText),
      el("span", { class: "mut tab", style: "margin-left:auto", "data-left": "1" }, `expires in ${clock(left * 1000)}`)),
    !p.file && !p.delete && !p.command ? null : el("div", { class: "note", style: "margin-top:6px" }, a.prompt || ""),
    ...body,
    el("div", { class: "row" }, el("button", { class: "b2 a", onclick: () => decide(true) }, yes),
      el("button", { class: "b2 n", onclick: () => decide(false) }, "Don't"),
      el("span", { class: "mut", style: "font-size:12.5px;margin-left:auto" }, "or just say “confirm”")));
}
function homeView() {
  const g = S.glance || {};
  const input = el("input", { id: "cmd", type: "text", maxlength: "500", autocomplete: "off", spellcheck: "false",
    placeholder: S.paused ? "Paused: press the power button below to resume" : "Ask Vyasa to do something…",
    oninput: (e) => { S.draft = e.target.value; }, onkeydown: (e) => { if (e.key === "Enter") send(e.target.value); } });
  input.value = S.draft;
  const voiceOn = g.voice && g.voice.mode === "voice";
  const hintParts = [];
  if (g.voice && g.voice.wake && g.voice.wake.available) hintParts.push(`Say “${g.voice.wake.phrase}”`);
  if (voiceOn) hintParts.push(`or press ${String(g.ptt_hotkey || "Ctrl+Space").toUpperCase()}`);
  hintParts.push(`${String(g.kill_hotkey || "Ctrl+Alt+V").toUpperCase()} stops everything`);
  const busy = ["thinking", "acting", "speaking", "confirm"].includes(S.state);
  return [header(S.lastHeard && busy ? el("span", { class: "mut", style: "overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, `“${S.lastHeard}”`) : null),
    busy || S.steps.length ? null : glanceTiles(),
    busy || S.steps.length ? null : el("div", { class: "chips" }, (g.suggestions || []).map((t) => el("button", { class: "chip", onclick: () => send(t) }, t))),
    stepsCard(), approvalCard(),
    S.lastSay && !S.approval ? el("div", { class: "reply" }, el("span", { class: "who" }, "VYASA"), S.lastSay) : null,
    el("div", { class: "input" }, input,
      voiceOn ? el("button", { class: "rb mic" + (S.state === "listening" ? " on" : ""), title: "Talk", onclick: () => api("/api/island/listen", "POST").catch(() => {}) }, icon("mic")) : null,
      el("button", { class: "rb go", title: "Send", onclick: () => send($("cmd").value) }, icon("up"))),
    el("div", { class: "hint" }, hintParts.join(" · "))];
}
function historyView() {
  const h = S.history;
  const search = el("input", { id: "q", type: "search", placeholder: "Search your tasks", value: S.q,
    oninput: (e) => { S.q = e.target.value; clearTimeout(historyView.t); historyView.t = setTimeout(loadHistory, 250); } });
  const out = [el("h2", null, "Task history"), el("div", { class: "search" }, icon("search"), search)];
  if (!h) return out.concat(el("div", { class: "empty" }, "Loading…"));
  const c = h.counts || {};
  out.push(el("div", { class: "card sum" },
    el("div", null, el("span", { class: "n" }, String(c.today || 0)), el("b", null, ` task${c.today === 1 ? "" : "s"} today`),
      el("div", { class: "mut", style: "font-size:12.5px;margin-top:4px" }, el("span", { class: "grn" }, "● "), `${c.fine || 0} went fine  `,
        c.declined ? el("span", { class: "amb" }, "● ") : null, c.declined ? `${c.declined} you said no  ` : "",
        c.failed ? el("span", { class: "red" }, "● ") : null, c.failed ? `${c.failed} didn't work` : "")),
    el("div", { class: "chips", style: "margin-left:auto" }, Object.entries(c.kinds || {}).slice(0, 5).map(([k, n]) => el("span", { class: "chip" }, `${title(k)} ${n}`)))));
  if (!h.items.length) return out.concat(el("div", { class: "empty" }, S.q ? "Nothing matches that." : "Nothing yet. Ask Vyasa to do something."));
  const groups = new Map();
  for (const r of h.items) {
    const d = new Date(r.ts * 1000), today = new Date();
    const key = d.toDateString() === today.toDateString() ? "Today"
      : d.toDateString() === new Date(today - 864e5).toDateString() ? "Yesterday" : d.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short" });
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(r);
  }
  for (const [day, rows] of groups) {
    out.push(el("div", { class: "day" }, day, el("small", null, `${rows.length} task${rows.length === 1 ? "" : "s"}`)));
    out.push(el("div", { class: "card", style: "padding:4px 14px;margin-top:0" }, rows.map((r) => {
      const k = r.steps && r.steps.length ? r.steps[0].kind : "answered";
      const [ic, col] = KINDS[k] || KINDS.other;
      const sub = r.steps && r.steps.length ? r.steps.map((s) => s.say || label(s.tool, {})).join(" → ") : (r.reply || "Answered");
      const tag = { done: ["DONE", "g"], answered: ["ANSWERED", "g"], declined: ["SKIPPED", "a"], failed: ["DIDN'T WORK", "r"], cancelled: ["STOPPED", "a"] }[r.outcome] || ["", "g"];
      return el("div", { class: "hrow" }, el("span", { class: "ico", style: `background:${col}` }, icon(ic)),
        el("div", { class: "body" }, el("b", null, r.text), el("span", null, sub)),
        el("span", { class: "mut", style: "font-size:12px" }, new Date(r.ts * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })),
        tag[0] ? el("span", { class: "tag " + tag[1] }, tag[0]) : null,
        el("button", { class: "b2 n sm", onclick: () => { api(`/api/island/history/${encodeURIComponent(r.id)}/again`, "POST").catch(() => {}); startTurn(); S.lastHeard = r.text; openPanel("home"); } }, "Run again"));
    })));
  }
  return out;
}
function updateMeter() {
  const f = document.querySelector(".meter .fill"), n = document.querySelector(".meter .score");
  if (f) f.style.width = Math.round(Math.min(1, S.wake.score || 0) * 100) + "%";
  if (n) n.textContent = (S.wake.score || 0).toFixed(2);
}
function libraryView() {
  const g = S.glance || {}, v = g.voice || {}, vs = S.voices, sf = S.safety || {};
  const tile = (ic, col, name, value, cls, onclick) => el("button", { class: "tile", onclick }, el("span", { class: "ti", style: `background:${col}` }, icon(ic)),
    el("div", null, el("b", null, name), el("small", { class: cls || "grn" }, value)));
  const wake = v.wake || {};
  const tiles = el("div", { class: "tiles" },
    tile("music", "#5BE49B", "Voice", vs ? title(vs.current || "") : title(v.preset || "—")),
    tile("target", "#5BE49B", "Wake word", wake.available ? `“${wake.phrase}”` : "Push-to-talk only", wake.available ? "grn" : "amb"),
    tile("key", "#c9d1ff", "Push-to-talk", String(g.ptt_hotkey || "ctrl+space").toUpperCase()),
    tile("power", "#ff9d9d", "Kill switch", S.paused ? "ON · all blocked" : "Off", S.paused ? "red" : "grn", () => api("/kill", "POST").then(refreshGlance)),
    tile("brain", "#9ff0c4", "Brain", g.models && g.models.ok === false ? "Offline" : "Local · ready", g.models && g.models.ok === false ? "red" : "grn"),
    tile("spark", "#ffd36b", "Memory", g.memory_pending ? `${g.memory_pending} to review` : "Up to date", g.memory_pending ? "amb" : "grn"),
    tile("folder", "#ffd36b", "Folders", `${(sf.folders || []).length || "?"} allowed`),
    tile("plane", "#c9d1ff", "Autopilot", "Trusted apps", "grn", () => openPanel("autopilot")),
    tile("eye", "#9ff0c4", "Vision", "On request"),
    tile("window", "#3aa0ff", "Full app", "Memory, safety…", "grn", () => window.open("/app", "_blank")));
  const voiceCard = el("div", { class: "card" },
    el("div", { style: "display:flex;align-items:center;font-weight:700;font-size:14px" }, "Voice & wake word",
      el("span", { class: "mut", style: "margin-left:auto;font-size:12px" }, "or say “switch to the female voice”")),
    vs ? el("div", { class: "pills" }, vs.presets.map((p) => el("button", {
      class: "b2 " + (p.key === vs.current ? "g" : "n"), disabled: !vs.voice_mode || null,
      title: p.downloaded ? "" : "Downloads once (about 60 MB)",
      onclick: () => { if (p.key !== vs.current) api("/api/island/voice", "POST", { preset: p.key }).then(loadVoices).catch((e) => { S.lastSay = e.message; render(); }); },
    }, `${p.name} · ${p.desc}`))) : el("div", { class: "empty" }, "Loading voices…"),
    vs && !vs.voice_mode ? el("div", { class: "note" }, "Voices can be changed when Vyasa runs with the microphone (not in typing mode).") : null,
    wake.available && wake.kind === "spoken" ? el("div", { class: "note" }, `Say “${wake.phrase}”: Vyasa hears it through whisper and chimes when it wakes. For a lighter, always-on check, train “Hey Vyasa” and save it as models/hey_vyasa.onnx (see the README).`)
      : wake.available ? el("div", { class: "meter" }, el("span", null, `“${wake.phrase}” score`),
      el("div", { class: "track" }, el("div", { class: "fill" }), el("div", { class: "mark", style: `left:${Math.round((wake.threshold || 0.5) * 100)}%` })),
      el("span", { class: "tab score" }, (S.wake.score || 0).toFixed(2)),
      el("span", { class: "mut" }, `trigger ${(wake.threshold || 0.5).toFixed(2)} · ${(wake.threshold_while_media || 0.7).toFixed(2)} while music plays`))
      : el("div", { class: "note" }, "No wake word loaded: use push-to-talk. Train “Hey Vyasa” and save it as models/hey_vyasa.onnx (see the README)."));
  return [el("h2", null, "Library"), tiles, voiceCard];
}
function autopilotView() {
  const apps = S.autopilot;
  const out = [el("h2", null, "Autopilot"),
    el("div", { class: "note" }, "Trust an app and Vyasa stops asking about routine confirmations there: pressing Enter, and OK / Yes / Continue / Apply in its dialogs. " +
      "It still asks every time for anything that sends, deletes, pays, installs or signs out, for clicks it can only find by reading the screen, and for every command, file change, setting and shutdown.")];
  if (!apps) return out.concat(el("div", { class: "empty" }, "Loading…"));
  if (!apps.length) return out.concat(el("div", { class: "empty" }, "Apps Vyasa works in show up here."));
  return out.concat(apps.map((a) => el("div", { class: "card apcard" },
    el("span", { class: "appico", style: `width:34px;height:34px;border-radius:10px;background:${a.trusted ? "#5BE49B" : "#2a2c31"};color:${a.trusted ? "#04140b" : "#ddd"}` }, icon(a.app === "vyasa-browser" ? "globe" : "app")),
    el("div", { class: "body" }, el("b", null, a.app === "vyasa-browser" ? "Vyasa's browser" : title(a.app)),
      el("span", null, `${a.actions || 0} action${a.actions === 1 ? "" : "s"}` + (a.auto ? ` · ${a.auto} on Autopilot` : ""))),
    a.trusted ? el("span", { class: "tag g" }, "TRUSTED") : null,
    el("button", { class: "b2 " + (a.trusted ? "n" : "g") + " sm", onclick: () => api("/api/island/autopilot", "POST", { app: a.app, trusted: !a.trusted }).then((r) => { S.autopilot = r.apps; render(); }) },
      a.trusted ? "Stop trusting" : "Trust"))));
}
/* ---------- the notch: one shell that springs between sizes, views that cross-fade inside it ----------
   Like urPal's island: the window never resizes (that's what makes resizing windows stutter). The shell's
   size is a spring driven here every frame, the old view blurs and fades out while the new one fades in,
   both centred, so the island grows evenly from the middle. Python cuts the window to the shape each frame. */
const WIDTH = { home: 680, history: 700, library: 760, autopilot: 680 };
const SPRING = { k: 260, c: 27 };             // ≈0.45 s settle with a light bounce (urPal: spring 0.48 s, bounce 0.2)
const RADIUS = { closed: 22, open: 32 };
const SHOULDER = { closed: 12, open: 20 };
const M = { w: 0, h: 0, vw: 0, vh: 0, tw: 0, th: 0, running: false, view: null, key: "", shapeKey: "" };
let hovered = false, leaveTimer = 0;

function renderNav() {
  const n = $("nav"); n.replaceChildren();
  const b = (view, ic, tip) => el("button", { class: S.view === view ? "on" : "", title: tip, onclick: () => openPanel(view) }, icon(ic));
  n.append(el("div", { class: "pill" }, b("home", "home", "Home"), b("history", "list", "History"), b("library", "grid", "Library")),
    el("div", { class: "pill" }, b("autopilot", "plane", "Autopilot"),
      el("button", { class: "kill" + (S.paused ? " on" : ""), title: S.paused ? "Resume (kill switch is on)" : "Kill switch: stop everything",
        onclick: () => api("/kill", "POST").then(refreshGlance).catch(() => {}) }, icon("power"))));
}
function quitButton() {
  return el("span", { class: "quit", title: "Quit Vyasa", onclick: (e) => { e.stopPropagation(); quitVyasa(); } }, el("span", { class: "q" }, icon("x")));
}
function quitVyasa() {
  const a = window.pywebview && window.pywebview.api;
  if (a && a.quit) a.quit();
}
function buildView() {
  if (!S.open) {
    const [kind, nodes] = closedView();
    const row = el("div", { class: "row", role: "button", tabindex: "0", "aria-label": "Open Vyasa",
      onclick: () => openPanel(S.approval ? "home" : S.view || "home"),
      onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") openPanel("home"); } }, ...nodes, quitButton());
    return ["closed-" + kind, row];
  }
  const page = el("div", { class: "page", style: `width:${WIDTH[S.view] || 680}px` },
    ...[].concat({ home: homeView, history: historyView, library: libraryView, autopilot: autopilotView }[S.view]()).filter(Boolean));
  return ["open-" + S.view, page];
}
function render() {
  document.body.classList.toggle("open", S.open);
  $("region").dataset.open = S.open;
  const focused = document.activeElement && document.activeElement.id;
  const caret = focused && document.activeElement.selectionStart;
  const [key, node] = buildView();
  const holder = $("views");
  if (key !== M.key || !M.view) {                       // a new view: the old one blurs out as this one comes in
    const old = M.view;
    if (old) {
      old.classList.add("out"); old.removeAttribute("id");
      setTimeout(() => old.remove(), 200);
    }
    const v = el("div", { class: "view in" }, node);
    holder.append(v);
    M.view = v; M.key = key;
    requestAnimationFrame(() => requestAnimationFrame(() => v.classList.remove("in")));
    observe(v);
  } else {
    M.view.replaceChildren(node);                       // same view: update in place (no fade)
  }
  if (S.open) renderNav();
  $("nav").classList.toggle("show", S.open);
  if (focused && $(focused)) { $(focused).focus({ preventScroll: true }); try { $(focused).setSelectionRange(caret, caret); } catch (_) { /* not a text box */ } }
  if (S.open) updateMeter();
  measure();
}

/* ---------- the spring ---------- */
let ro = null;
function observe(v) {
  if (ro) ro.disconnect();
  ro = new ResizeObserver(measure);
  ro.observe(v);
}
function measure() {
  if (!M.view) return;
  const tw = Math.ceil(M.view.offsetWidth), th = Math.ceil(M.view.offsetHeight);
  if (!tw || !th) return;
  if (!M.w) { M.w = tw; M.h = th; }                     // first frame: no animation from zero
  if (tw !== M.tw || th !== M.th) { M.tw = tw; M.th = th; start(); }
  else if (!M.running) frame();
}
function start() {
  if (M.running) return;
  M.running = true; M.last = performance.now();
  requestAnimationFrame(step);
}
function step(now) {
  const dt = Math.min(0.032, (now - M.last) / 1000); M.last = now;
  for (const [p, v, t] of [["w", "vw", "tw"], ["h", "vh", "th"]]) {
    const a = SPRING.k * (M[t] - M[p]) - SPRING.c * M[v];
    M[v] += a * dt; M[p] += M[v] * dt;
  }
  const settled = Math.abs(M.tw - M.w) < 0.4 && Math.abs(M.th - M.h) < 0.4 && Math.abs(M.vw) < 4 && Math.abs(M.vh) < 4;
  if (settled) { M.w = M.tw; M.h = M.th; M.vw = M.vh = 0; }
  frame();
  if (settled) { M.running = false; return; }
  requestAnimationFrame(step);
}
function pin() {                               // the island hangs from the screen's top edge: nothing may scroll it
  const shell = $("shell");
  if (shell.scrollTop || shell.scrollLeft) { shell.scrollTop = 0; shell.scrollLeft = 0; }
  if (window.scrollX || window.scrollY) window.scrollTo(0, 0);
}
function frame() {
  pin();
  const shell = $("shell"), region = $("region"), nav = $("nav");
  const w = Math.max(40, M.w), h = Math.max(20, M.h);
  const sh = S.open ? SHOULDER.open : SHOULDER.closed;
  region.style.setProperty("--sh", sh + "px");
  shell.style.width = w + "px"; shell.style.height = h + "px";
  nav.style.top = (h + 14) + "px";
  sendShape();
}

/* ---------- the window takes the island's shape (Python, Win32 region) ---------- */
function sendShape() {
  const a = window.pywebview && window.pywebview.api;
  if (!a || !a.shape) return;
  if (M.fallback) return fitWindow(a);
  const k = window.devicePixelRatio || 1, px = (v) => Math.round(v * k);
  const sb = $("shell").getBoundingClientRect();
  const sh = parseFloat(getComputedStyle($("region")).getPropertyValue("--sh")) || 12;
  const r = parseFloat(getComputedStyle($("shell")).borderBottomLeftRadius) || 22;
  const boxes = [{ t: "shell", x: px(sb.left), y: px(sb.top), w: px(sb.width), h: px(sb.height), r: px(r), s: px(sh) }];
  if ($("nav").classList.contains("show")) {
    document.querySelectorAll("#nav .pill").forEach((p) => {
      const b = p.getBoundingClientRect();
      boxes.push({ t: "pill", x: px(b.left), y: px(b.top), w: px(b.width), h: px(b.height), r: px(b.height / 2) });
    });
  }
  const key = JSON.stringify(boxes);
  if (key === M.shapeKey) return;
  M.shapeKey = key;
  Promise.resolve(a.shape(key)).then((ok) => {
    if (ok === false && !M.fallback) { M.fallback = true; M.shapeKey = ""; fitWindow(a); }   // Windows said no
  }).catch(() => {});
}
/* The fallback when Windows won't cut the window to the notch: the window shrinks to the island instead. */
function fitWindow(a) {
  if (!a.fit) return;
  const rb = $("region").getBoundingClientRect();
  let w = rb.width, h = rb.height;
  if ($("nav").classList.contains("show")) {
    const nb = $("nav").getBoundingClientRect();
    w = Math.max(w, nb.width); h = Math.max(h, nb.bottom);
  }
  const key = `fit:${Math.ceil(w)}x${Math.ceil(h)}`;
  if (key === M.shapeKey) return;
  M.shapeKey = key;
  a.fit(Math.ceil(w), Math.ceil(h));
}

/* ---------- opening and closing ---------- */
function openPanel(view) {
  S.open = true; S.view = view || S.view || "home";
  if (S.view === "history") loadHistory();
  if (S.view === "library") { loadVoices(); api("/api/island/wake-meter", "POST", { seconds: 60 }).catch(() => {}); }
  if (S.view === "autopilot") loadAutopilot();
  refreshGlance();
  render();
  if (S.view === "home") setTimeout(() => $("cmd") && $("cmd").focus({ preventScroll: true }), 60);
}
function closePanel() { if (!S.open) return; S.open = false; render(); }
function mayClose() {
  const typing = document.activeElement && document.activeElement.tagName === "INPUT" && document.activeElement.value;
  return S.open && !S.approval && !typing;
}
/* Start the native window once pywebview is ready. Its "pywebviewready" event can fire before this script
   has loaded, so also check for the bridge directly and poll until it's there. */
let nativeStarted = false;
// Safe mode (default): the window resizes to fit the notch. On some PCs Windows ignores a window's shape,
// which left a black box around the island. Set SHAPED_WINDOW = true to try the cut-to-shape window again.
const SHAPED_WINDOW = false;
if (!SHAPED_WINDOW) M.fallback = true;
async function startNative() {
  const a = window.pywebview && window.pywebview.api;
  if (nativeStarted || !a || !a.setup) return false;
  nativeStarted = true;
  document.body.classList.remove("browser"); document.body.classList.add("native");
  try { if ((await a.setup()) === false) M.fallback = true; }   // no shaping: shrink-to-fit instead
  catch (_) { M.fallback = true; }
  M.shapeKey = ""; frame();
  // Windows can drop a window's shape when it's shown or restyled: send it again a few times a second,
  // as urPal does. Unchanged shapes cost nothing on the Python side.
  setInterval(() => { M.shapeKey = ""; sendShape(); }, 250);
  return true;
}
window.addEventListener("pywebviewready", startNative);
window.addEventListener("keydown", (e) => { if (e.key === "Escape" && S.open && !S.approval) closePanel(); });
window.addEventListener("blur", () => { setTimeout(() => { if (!document.hasFocus() && mayClose() && window.pywebview) closePanel(); }, 350); });

document.addEventListener("DOMContentLoaded", () => {
  if (!window.pywebview) document.body.classList.add("browser");
  const poll = setInterval(async () => { if (nativeStarted || await startNative()) clearInterval(poll); }, 100);
  setTimeout(() => clearInterval(poll), 15000);
  const region = $("region");
  $("shell").addEventListener("scroll", pin);
  window.addEventListener("scroll", pin, true);
  region.addEventListener("pointerenter", () => { hovered = true; clearTimeout(leaveTimer); region.classList.add("hover"); });
  region.addEventListener("pointerleave", () => {
    hovered = false; region.classList.remove("hover");
    leaveTimer = setTimeout(() => { if (!hovered && mayClose() && !$("nav").matches(":hover")) closePanel(); }, 900);
  });
  $("nav").addEventListener("pointerenter", () => clearTimeout(leaveTimer));
  connect();
  setTimeout(() => { S.greeted = true; render(); }, 2500);
  setInterval(() => { S.glanceIdx++; if (!S.open) render(); }, 6000);
  setInterval(() => { if (["thinking", "acting"].includes(S.state) || S.approval) { if (!S.open) render(); tickCountdown(); } }, 1000);
  setInterval(refreshGlance, 20000);
  setInterval(() => { if (S.open && S.view === "library") api("/api/island/wake-meter", "POST", { seconds: 60 }).catch(() => {}); }, 50000);
  render();
});
