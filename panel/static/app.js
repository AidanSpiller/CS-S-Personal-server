"use strict";
const $ = (id) => document.getElementById(id);
let state = null, maps = [], tab = "overview", consoleNext = -1, jobOpen = false, jobHidden = null, lastJob = null;

// Player names and log lines come from other people, so everything is added as text, never as HTML.
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v === true) el.setAttribute(k, "");
    else if (v !== false && v != null) el.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c != null && c !== false) el.append(c);
  return el;
}

const ICONS = {
  critical: ["M8 1.5 15 14.5H1z", "#dc3c3d", "#fff"],
  warning: ["M8 1.5 15 14.5H1z", "#fbb315", "#16262a"],
  info: ["M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1z", "#7b8f94", "#fff"],
  good: ["M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1z", "#0aac23", "#fff"],
};
const WORDS = { critical: "Broken", warning: "Warning", info: "Note", good: "Good" };
function icon(kind) {
  const ns = "http://www.w3.org/2000/svg", [shape, fill, ink] = ICONS[kind];
  const svg = document.createElementNS(ns, "svg");
  for (const [k, v] of Object.entries({ viewBox: "0 0 16 16", width: 20, height: 20, role: "img", "aria-label": WORDS[kind] })) svg.setAttribute(k, v);
  const body = document.createElementNS(ns, "path"); body.setAttribute("d", shape); body.setAttribute("fill", fill);
  const mark = document.createElementNS(ns, "path");
  mark.setAttribute("d", kind === "good" ? "M4.8 8.2 7 10.4 11.2 6" : "M8 6v4M8 12v.4");
  mark.setAttribute("stroke", ink); mark.setAttribute("stroke-width", "1.7"); mark.setAttribute("fill", "none"); mark.setAttribute("stroke-linecap", "round");
  svg.append(body, mark);
  return svg;
}

async function api(path, body) {
  const opts = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json", "X-Surf": "1" }, body: JSON.stringify(body) };
  let r;
  try { r = await fetch("/api/" + path, opts); } catch { throw new Error("The panel is not answering"); }
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && path !== "login") { showLogin(); throw new Error("Signed out"); }
  if (!r.ok) throw new Error(data.error || "That did not work");
  return data;
}

let toastTimer;
function toast(msg) {
  $("toast").textContent = msg; $("toast").hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { $("toast").hidden = true; }, 5000);
}
async function act(path, body, message) {
  try {
    const r = await api(path, body);
    if (message) toast(message);
    if (r.id && "running" in r) { jobHidden = null; jobOpen = false; }
    await refresh();
    return r;
  } catch (e) { toast(e.message); }
}

const clock = (s) => { const m = Math.floor(s / 60), x = (s - m * 60).toFixed(3).padStart(6, "0"); return m ? `${m}:${x}` : x.replace(/^0(?=\d)/, ""); };
const span = (s) => s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : s < 172800 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86400)} days`;
const ago = (t) => { const s = Date.now() / 1000 - t; return s < 20 ? "just now" : span(s) + " ago"; };
const layout = (m) => !m.zoned ? "no timer zones" : (m.stages > 1 ? `${m.stages} stages` : "linear") + (m.bonuses ? `, ${m.bonuses} bonus${m.bonuses > 1 ? "es" : ""}` : "");

function showLogin() { $("app").hidden = true; $("login").hidden = false; $("password").focus(); }

$("login").addEventListener("submit", async (e) => {
  e.preventDefault(); $("login-error").textContent = "";
  try { await api("login", { password: $("password").value }); $("password").value = ""; start(); }
  catch (err) { $("login-error").textContent = err.message; }
});
$("logout").addEventListener("click", async () => { await api("logout", {}).catch(() => {}); showLogin(); });

// ------------------------------------------------------------------- overview

function drawStatus() {
  const s = state.server;
  $("hostname").textContent = state.hostname || "Surf server";
  document.title = (state.issues || []).some((i) => i.severity === "critical") ? "⚠ " + $("hostname").textContent : $("hostname").textContent;
  $("status").textContent = s ? `Running ${s.map}, ${s.players.length} playing, on this map for ${span(s.uptime || 0)}`
    : state.service === "active" || state.service === "activating" ? "Starting or changing map" : "Stopped";
}

const openDetails = new Set();
function drawIssues() {
  const list = state.issues || [];
  $("problem-count").textContent = list.length || "";
  const rows = list.map((i) => {
    const when = i.live ? "Now" : (i.count > 1 ? `${i.count} times, last ${ago(i.last)}` : ago(i.last));
    const more = i.where && h("details", { open: openDetails.has(i.id), ontoggle: (e) => e.target.open ? openDetails.add(i.id) : openDetails.delete(i.id) },
      h("summary", {}, "Technical details"), h("pre", {}, i.where));
    return h("article", { class: "issue" }, icon(i.severity), h("span", { class: "name" }, i.title),
      h("button", { class: "quiet small", onclick: () => act("dismiss", { id: i.id }) }, "Dismiss"),
      h("div", { class: "detail" }, i.detail), i.hint && h("div", {}, i.hint), h("div", { class: "when" }, when), more && h("div", {}, more));
  });
  if (state.panel_error) rows.unshift(h("article", { class: "issue" }, icon("critical"), h("span", { class: "name" }, state.panel_error)));
  $("issues").replaceChildren(...(rows.length ? rows : [h("p", { class: "clear" }, icon("good"), "No problems found")]));
}

function doing(p) {
  if (p.team < 2) return "Spectating";
  if (!p.running) return p.practice ? "Practising" : "Timer stopped";
  const where = p.track ? `bonus ${p.track}` : state.server.stages > 1 ? `stage ${p.stage}` : "map";
  return `${where}, ${clock(p.time)}${p.practice ? ", practising" : ""}`;
}
function drawPlayers() {
  const list = state.server ? state.server.players : [];
  $("player-count").textContent = list.length || "";
  if (!list.length) { $("players").replaceChildren(h("p", { class: "muted" }, state.server ? "Nobody is on right now." : "The server is not running.")); return; }
  $("players").replaceChildren(h("div", { class: "scroll" }, h("table", {},
    h("tr", {}, h("th", {}, "Name"), h("th", {}, "Doing"), h("th", { class: "num" }, "Ping"), h("th", { class: "num" }, "Online"), h("th")),
    list.map((p) => h("tr", {}, h("td", {}, p.name), h("td", { class: "time" }, p.ingame ? doing(p) : "Joining or downloading"), h("td", { class: "num" }, p.ping),
      h("td", { class: "num" }, span(p.connected)),
      h("td", { class: "act" },
        p.admin ? h("span", { class: "muted" }, "Admin ") : p.steamid && h("button", { class: "small", onclick: () => confirm(`Give ${p.name} full control of the server in game?`) && act("admin", { steamid: p.steamid, name: p.name, on: true }, `${p.name} is now an admin`) }, "Make admin"),
        h("button", { class: "small", onclick: () => confirm(`Kick ${p.name}?`) && act("kick", { userid: p.userid }, `Kicked ${p.name}`) }, "Kick")))))));
}

function drawPicker() {
  const find = $("map-filter").value.trim().toLowerCase(), busy = state.job && state.job.running, now = state.server && state.server.map;
  const here = maps.filter((m) => m.installed), show = here.filter((m) => m.name.toLowerCase().includes(find));
  const key = JSON.stringify([find, busy, now, show]);
  if ($("map-pick").dataset.key === key) return;
  $("map-pick").dataset.key = key;
  $("map-pick").replaceChildren(...(show.length ? show.map((m) => h("li", {}, h("button", { disabled: m.name === now || busy || !state.server, onclick: () => act("map", { map: m.name }) },
    m.name, h("span", { class: "muted" }, m.name === now ? "Playing now" : layout(m)))))
    : [h("li", {}, h("button", { disabled: true, class: "muted" }, here.length ? "No map matches" : "No maps installed"))]));
}

function drawJoin() {
  const s = state.server, key = JSON.stringify([s && s.address, state.join_password, state.lan]);
  if ($("join").dataset.key === key) return;
  $("join").dataset.key = key;
  if (!s || !s.address) { $("join").replaceChildren(h("p", { class: "muted" }, "Shown once the server is running.")); return; }
  const line = (state.join_password ? `password ${state.join_password}; ` : "") + `connect ${s.address}`;
  const local = !s.relay && state.lan && `${line.split("connect ")[0]}connect ${state.lan}`;
  $("join").replaceChildren(h("div", {}, h("p", { class: "muted" }, "Friends paste this in the CS:S console:"), h("code", {}, line),
    h("button", { onclick: () => copy(line) }, "Copy"),
    s.relay && h("p", { class: "muted" }, "This is a Steam relay address. It changes every time the server restarts."),
    local && [h("p", { class: "muted gap" }, "On the same network as the server:"), h("code", {}, local), h("button", { onclick: () => copy(local) }, "Copy")]));
}
function copy(text) {
  const t = h("textarea", { class: "copy" }); t.value = text; document.body.append(t); t.select();  // works without https, unlike navigator.clipboard
  const ok = document.execCommand("copy"); t.remove(); toast(ok ? "Copied" : "Could not copy, select the text instead");
}

function drawJob() {
  const j = state.job;
  if (lastJob && j && lastJob.id === j.id && lastJob.running && !j.running) { loadMaps(); if (tab === "maintenance") loadBackups(); if (!j.ok) jobOpen = true; }
  lastJob = j;
  $("job").hidden = !j || jobHidden === j.id;
  if ($("job").hidden) return;
  $("job").className = j.running ? "" : j.ok ? "done" : "failed";
  $("job-title").textContent = j.title;
  $("job-state").textContent = j.running ? (j.log.at(-1) || "working") : j.ok ? "done" : "failed: " + (j.log.at(-1) || "").replace(/^surfctl: /, "");
  $("job-log").hidden = !jobOpen; $("job-log").textContent = j.log.join("\n");
  $("job-toggle").textContent = jobOpen ? "Hide output" : "Show output"; $("job-toggle").hidden = !j.log.length;
  $("job-close").hidden = j.running;
}
$("job-toggle").addEventListener("click", () => { jobOpen = !jobOpen; drawJob(); });
$("job-close").addEventListener("click", () => { jobHidden = state.job.id; drawJob(); });
$("map-filter").addEventListener("input", drawPicker);

// ----------------------------------------------------------------------- maps

async function loadMaps(refreshRepo) {
  let data;
  try { data = await api("maps" + (refreshRepo ? "?refresh=1" : "")); } catch { return; }
  maps = data.maps;
  const fresh = maps.filter((m) => !m.installed).length;
  $("maps-all").disabled = !fresh;
  $("maps-all").textContent = fresh ? `Install ${fresh} new map${fresh > 1 ? "s" : ""}` : "All maps installed";
  $("maps-note").textContent = data.error || `Players download maps from ${data.source}. Maps added there show up here.`;
  $("maps-table").replaceChildren(h("tr", {}, h("th", {}, "Map"), h("th", {}, "Layout"), h("th", { class: "num" }, "Tier"), h("th", {}, "Players can download"), h("th")),
    ...maps.map((m) => h("tr", {}, h("td", {}, m.name), h("td", {}, layout(m)), h("td", { class: "num" }, m.tier ?? ""), h("td", {}, m.fastdl ? "Yes" : data.error ? "Unknown" : "No, not on FastDL"),
      h("td", { class: "act" }, m.installed ? h("button", { class: "small", onclick: () => act("map", { map: m.name }) }, "Switch")
        : h("button", { class: "small primary", onclick: () => act("install", { map: m.name }) }, `Install (${Math.round(m.size / 1e6)} MB)`)))));
  const select = $("records-map"), chosen = select.value || (state && state.server && state.server.map) || "";
  select.replaceChildren(...maps.filter((m) => m.installed).map((m) => h("option", { value: m.name, selected: m.name === chosen }, m.name)));
  if (state) drawPicker();
}
$("maps-refresh").addEventListener("click", () => loadMaps(true).then(() => toast("Checked")));
$("maps-all").addEventListener("click", () => act("install", { all: true }));

// -------------------------------------------------------------------- records

async function loadRecords() {
  const data = await api("records?map=" + encodeURIComponent($("records-map").value)).catch((e) => toast(e.message));
  if (!data) return;
  const date = (t) => t ? new Date(t * 1000).toLocaleDateString() : "";
  $("boards").replaceChildren(...(data.boards.length ? data.boards.map((b) => h("div", {}, h("h3", {}, b.title), h("table", {},
    b.rows.map((r, n) => h("tr", {}, h("td", { class: "num" }, n + 1), h("td", {}, r.name), h("td", { class: "num" }, clock(r.time)), h("td", { class: "num muted" }, n ? "+" + clock(r.time - b.rows[0].time) : ""))))))
    : [h("p", { class: "muted" }, "Nobody has finished this map yet.")]));
  $("recent").replaceChildren(...(data.recent.length ? [h("tr", {}, h("th", {}, "Map"), h("th", {}, "Part"), h("th", {}, "Player"), h("th", { class: "num" }, "Time"), h("th", { class: "num" }, "Date")),
    ...data.recent.map((r) => h("tr", {}, h("td", {}, r.map), h("td", {}, r.stage ? `Stage ${r.stage}` : r.track ? `Bonus ${r.track}` : "Map"), h("td", {}, r.name || "unknown"), h("td", { class: "num" }, clock(r.time)), h("td", { class: "num" }, date(r.date))))]
    : [h("tr", {}, h("td", { class: "muted" }, "No records yet."))]));
}
$("records-map").addEventListener("change", loadRecords);

// -------------------------------------------------------------------- console

async function loadConsole() {
  const data = await api("console?after=" + consoleNext).catch(() => null);
  if (!data) return;
  const box = $("console"), bottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  if (data.reset && consoleNext !== -1) box.append(h("b", {}, "\n--- server restarted ---\n"));
  consoleNext = data.next;
  if (data.text) box.append(data.text);
  while (box.childNodes.length > 400) box.firstChild.remove();
  if (bottom) box.scrollTop = box.scrollHeight;
}
$("command").addEventListener("submit", async (e) => {
  e.preventDefault();
  const command = $("command-text").value.trim();
  if (!command) return;
  $("command-text").value = "";
  try {
    const r = await api("command", { command });
    $("console").append(h("b", {}, `\n> ${command}\n`), r.output);
    $("console").scrollTop = $("console").scrollHeight;
  } catch (err) { toast(err.message); }
});

// ---------------------------------------------------------------- maintenance

async function loadBackups() {
  const data = await api("backups").catch(() => null);
  if (!data) return;
  $("versions").replaceChildren(...Object.entries(data.versions).filter(([, v]) => v).flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, String(v))]));
  drawProgram(data.program);
  $("admins").replaceChildren(...(data.admins.length ? data.admins.map((a) => h("li", {}, a, h("button", { class: "small", onclick: () => confirm(`Remove ${a} as admin?`) && act("admin", { steamid: a, on: false }, "Removed").then(loadBackups) }, "Remove")))
    : [h("li", { class: "muted" }, "None yet. Join the server, then press Make admin next to your name on Overview.")]));
  $("backups").replaceChildren(...(data.backups.length ? data.backups.map((b) => h("tr", {}, h("td", {}, new Date(b.at * 1000).toLocaleString(), h("div", { class: "muted" }, b.kind === "mods" ? "Mods before an update" : b.name.replace(/^data-\d+-\d+-|\.tar\.gz$/g, "").replace(/-/g, " "))),
    h("td", { class: "num" }, (b.size / 1e6).toFixed(1) + " MB"), h("td", { class: "act" }, h("button", { class: "small", onclick: () => confirm("Put this backup back? The server restarts. Your current records are backed up first.") && act("restore", { name: b.name }) }, "Restore"))))
    : [h("tr", {}, h("td", { class: "muted" }, "No backups yet."))]));
}
function drawProgram(p) {
  if (!p) return;
  const when = p.at ? ` Last checked ${ago(p.at)}.` : "";
  const found = {
    current: "This is the newest version.",
    available: "A newer version is on GitHub.",
    postponed: `A newer version is waiting until nobody is playing${p.title ? ": " + p.title : ""}.`,
    installing: "Installing a newer version.",
    updated: "Updated to the newest version.",
    failed: `The last update did not work: ${(p.message || "unknown reason").replace(/\.?$/, ".")}`,
  }[p.state] || p.message || "Not checked yet.";
  $("program").textContent = p.checking ? "Checking GitHub for a newer version..." : found + when +
    (p.auto ? " Checks by itself every time the panel starts." : " Automatic updates are off (AUTO_UPDATE=0).");
  $("selfupdate").disabled = p.checking;
  if (p.checking) setTimeout(() => { if (tab === "maintenance") loadBackups(); }, 4000);
}
$("selfupdate").addEventListener("click", () => confirm("Check GitHub for a newer version of this program and install it? If there is one, the server makes a backup and restarts, and the panel reloads.")
  && act("selfupdate", {}, "Checking for updates").then(loadBackups));
$("server-actions").addEventListener("click", (e) => {
  const action = e.target.dataset.action;
  if (!action) return;
  const n = state.server ? state.server.players.length : 0;
  if (action !== "start" && n && !confirm(`${n} player${n > 1 ? "s are" : " is"} on. ${action === "stop" ? "Stop" : "Restart"} anyway?`)) return;
  act("server", { action });
});
$("update").addEventListener("click", () => confirm("Update CS:S and the mods now? The server goes down for a few minutes.") && act("update", {}));
$("backup").addEventListener("click", () => act("backup", {}));
$("admin-add").addEventListener("submit", (e) => { e.preventDefault(); act("admin", { steamid: $("admin-id").value, on: true }, "Added").then((r) => { if (r) { $("admin-id").value = ""; loadBackups(); } }); });

// ---------------------------------------------------------------------- frame

function show(name) {
  tab = name; history.replaceState(null, "", "#" + name);
  document.querySelectorAll("[data-page]").forEach((s) => { s.hidden = s.dataset.page !== name; });
  document.querySelectorAll("[data-tab]").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === name));
  if (name === "maps") loadMaps(); else if (name === "records") loadRecords(); else if (name === "maintenance") loadBackups();
  else if (name === "console") loadConsole().then(() => { $("console").scrollTop = $("console").scrollHeight; });
}
document.querySelector("nav").addEventListener("click", (e) => e.target.dataset.tab && show(e.target.dataset.tab));

async function refresh() {
  state = await api("state");
  if (!state.ready) return;
  drawStatus(); drawIssues(); drawPlayers(); drawPicker(); drawJoin(); drawJob();
}
let looping = false;
async function loop() {
  if (looping) return;
  looping = true;
  for (;;) {
    if ($("app").hidden) break;
    if (!document.hidden) { await refresh().catch((e) => { if (!$("app").hidden) $("status").textContent = e.message; }); if (tab === "console") await loadConsole(); }
    await new Promise((r) => setTimeout(r, state && state.job && state.job.running ? 1000 : 3000));
  }
  looping = false;
}
async function start() {
  try { await refresh(); } catch { return; }
  $("login").hidden = true; $("app").hidden = false;
  await loadMaps();
  show(["overview", "maps", "records", "console", "maintenance"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "overview");
  loop();
}
start();
