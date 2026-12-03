"use strict";

// Helpers

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ESC[c]);
const pad = (n) => String(n).padStart(2, "0");
const plural = (n, word, many) => `${n} ${n === 1 ? word : many || word + "s"}`;
const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : "");
const baseName = (p) => String(p || "").split(/[\\/]/).pop();
const DL_ICON = `<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path d="M8 2v8m-3.5-3.5L8 10l3.5-3.5M3 13h10" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
const downloadUrl = (slug, n) => `/download/${encodeURIComponent(slug)}/${n}`;
const STATUSES = ["fetched", "characters", "scripted", "rendered"];
const FINISHED = new Set(["done", "failed", "cancelled", "stopped", "skipped", "lost"]);
const FAILED = new Set(["failed", "lost"]);
const IMPORTANCE = ["major", "recurring", "minor", "one_off"];
const NEXT = {
  fetched: { label: "Characters", kind: "character-pass" },
  characters: { label: "Script", kind: "screenplay" },
  scripted: { label: "Render", kind: "render" },
};
const PLAY_SVG = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 2.5v11l9.5-5.5z"/></svg>';
const PAUSE_SVG = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 2.5h3v11h-3zM9.5 2.5h3v11h-3z"/></svg>';

function clock(sec) {
  sec = Math.max(0, Math.round(sec || 0));
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}

function span(sec) {
  if (sec == null || !isFinite(sec)) return "";
  sec = Math.max(0, Math.round(sec));
  if (sec < 60) return `${sec}s`;
  const m = Math.round(sec / 60);
  if (m < 60) return `${m}m`;
  return `${Math.floor(m / 60)}h ${pad(m % 60)}m`;
}

function hours(sec) {
  if (!sec) return "0 min";
  return sec >= 3600 ? `${(sec / 3600).toFixed(1)} h` : `${Math.round(sec / 60)} min`;
}

function when(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d)) return String(iso);
  const now = new Date();
  const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return time;
  const y = new Date(now);
  y.setDate(now.getDate() - 1);
  if (d.toDateString() === y.toDateString()) return `yesterday ${time}`;
  const opts = { month: "short", day: "numeric" };
  if (d.getFullYear() !== now.getFullYear()) opts.year = "numeric";
  return `${d.toLocaleDateString([], opts)} ${time}`;
}

function elapsed(fromIso, toIso) {
  const a = Date.parse(fromIso), b = toIso ? Date.parse(toIso) : Date.now();
  return isNaN(a) || isNaN(b) ? null : (b - a) / 1000;
}

// The clock time `sec` seconds from now, with the weekday when that is another day.
function clockIn(sec) {
  if (sec == null || !isFinite(sec)) return "";
  const d = new Date(Date.now() + sec * 1000);
  const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return d.toDateString() === new Date().toDateString() ? time : `${d.toLocaleDateString([], { weekday: "short" })} ${time}`;
}

const gb = (n) => (n ? `${(n / 2 ** 30).toFixed(1)} GB` : "?");

function hue(id) {
  let h = 7;
  for (const c of String(id)) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return h % 360;
}

function chip(id, label) {
  if (id === "narrator") return `<span class="chip narrator">${esc(label || "Narrator")}</span>`;
  return `<span class="chip" style="--h:${hue(id)}" title="${esc(id)}">${esc(label || id)}</span>`;
}

// How many chapters something is in, for a row that has no room for the list.
function chapterSpan(nums) {
  if (nums.length <= 3) return nums.length ? `ch ${rangeText(nums)}` : "";
  return `${nums.length} chapters, ${Math.min(...nums)} to ${Math.max(...nums)}`;
}

function rangeText(nums) {
  const out = [];
  let start = null, prev = null;
  for (const n of nums) {
    if (start === null) start = prev = n;
    else if (n === prev + 1) prev = n;
    else { out.push(start === prev ? `${start}` : `${start}-${prev}`); start = prev = n; }
  }
  if (start !== null) out.push(start === prev ? `${start}` : `${start}-${prev}`);
  return out.join(", ");
}

// An explanation that stays folded until it is asked for.
function how(key, html) {
  return `<details class="more how" data-key="how:${key}"><summary>How this works</summary><div class="small muted">${html}</div></details>`;
}

function options(list, selected) {
  return list.map((o) => {
    const [value, label] = Array.isArray(o) ? o : [o, o];
    return `<option value="${esc(value)}"${String(value) === String(selected) ? " selected" : ""}>${esc(label)}</option>`;
  }).join("");
}

const store = {
  get(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw == null ? fallback : JSON.parse(raw);
    } catch (e) {
      return fallback;
    }
  },
  set(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch (e) {
      return;
    }
  },
};

// Server

async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  let data = {};
  try {
    data = await res.json();
  } catch (e) {
    data = {};
  }
  if (!res.ok) throw new Error(data.error || `${res.status} ${res.statusText}`);
  return data;
}

const get = (path, signal) => api(path, signal ? { signal } : {});
const post = (path, body) => api(path, {
  method: "POST", headers: { "Content-Type": "application/json", "X-Serial-Audio": "1" }, body: JSON.stringify(body || {}),
});

async function upload(slug, file) {
  const q = new URLSearchParams({ name: file.name });
  if (slug) q.set("slug", slug);
  const res = await fetch(`/api/upload?${q}`, { method: "POST", body: file, headers: { "X-Serial-Audio": "1" } });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `upload failed (${res.status})`);
  return data;
}

async function queue(jobs) {
  const res = await post("/api/jobs", { jobs });
  const made = res.jobs.length === 1 ? `Queued: ${res.jobs[0].title}` : `Queued ${res.jobs.length} jobs`;
  const had = res.already ? `${res.already === 1 ? "1 render was" : `${res.already} renders were`} in the queue already` : "";
  toast(!had ? made : res.jobs.length ? `${made}. ${had}` : `Nothing new to queue: ${had}`);
  await poll();
  return res.jobs;
}

function toast(message, bad = false) {
  const el = document.createElement("div");
  el.className = "toast" + (bad ? " bad" : "");
  el.textContent = message;
  $("#toasts").append(el);
  setTimeout(() => el.remove(), bad ? 9000 : 3500);
}

// Saving chapters into a folder on this device, for an audiobook player that reads one folder per book

const canSaveToFolder = "showDirectoryPicker" in window;
const saveMark = (c) => `${c.audio.bytes}-${c.rendered_at || ""}`;

function unsaved(slug, sd) {
  const saved = store.get(`saved:${slug}`, {});
  return sd.chapters.filter((c) => c.audio && c.save_name && saved[c.number]?.mark !== saveMark(c));
}

function kv(mode, fn) {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open("serial-audio", 1);
    open.onupgradeneeded = () => open.result.createObjectStore("kv");
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const tx = open.result.transaction("kv", mode);
      const req = fn(tx.objectStore("kv"));
      tx.oncomplete = () => { open.result.close(); resolve(req.result); };
      tx.onerror = () => { open.result.close(); reject(tx.error); };
    };
  });
}

// The folder picked before, when the browser still allows writing to it, else a newly picked one
async function bookRoot() {
  let root = await kv("readonly", (s) => s.get("book-root")).catch(() => null);
  const mode = { mode: "readwrite" };
  if (root && (await root.queryPermission(mode)) !== "granted" && (await root.requestPermission(mode)) !== "granted") root = null;
  if (!root) {
    root = await window.showDirectoryPicker({ id: "audiobooks", ...mode });
    await kv("readwrite", (s) => s.put(root, "book-root")).catch(() => null);
  }
  return root;
}

// The folder a serial's chapters are in on this device. A device that saved them before a serial could have a
// short title kept no record of the folder, which was the one of the serial's title.
const savedIn = (slug, sd) => store.get(`savedIn:${slug}`, null) || sd.folder_of_title || sd.folder;

// Whether chapters of the serial are saved on this device under another folder name than the serial has now.
const savedElsewhere = (slug, sd) => savedIn(slug, sd) !== sd.folder && Object.keys(store.get(`saved:${slug}`, {})).length > 0;

// null for a folder or a file that is not there. Any other failure is thrown.
const gone = (err) => {
  if (err.name === "NotFoundError") return null;
  throw err;
};

// Moves the chapters that were saved under the serial's earlier folder name into the folder it has now, and
// removes the earlier folder when that leaves it empty. A chapter deleted from the folder stays deleted. Returns
// how many it moved. A chapter that can't be read fails the move, which the next press takes up again.
async function moveSaved(root, slug, sd) {
  const was = savedIn(slug, sd);
  const old = was === sd.folder ? null : await root.getDirectoryHandle(was).catch(gone);
  const folder = old ? await root.getDirectoryHandle(sd.folder, { create: true }) : null;
  let moved = 0;
  // two names that differ only in case are one folder on a disk that ignores case
  if (old && !(await old.isSameEntry(folder))) {
    for (const { name } of Object.values(store.get(`saved:${slug}`, {}))) {
      const file = await old.getFileHandle(name).then((h) => h.getFile()).catch(gone);
      if (!file) continue;
      const out = await (await folder.getFileHandle(name, { create: true })).createWritable();
      await out.write(file);
      await out.close();
      await old.removeEntry(name);
      moved += 1;
    }
    // a folder that still holds a file stays
    await root.removeEntry(was).catch(() => null);
  }
  store.set(`savedIn:${slug}`, sd.folder);
  return moved;
}

// Writes each chapter that is new, or rendered again, since it was last saved. A chapter deleted from the folder
// stays deleted. Returns how many it wrote.
async function saveChapters(root, slug, sd, onProgress) {
  const folder = await root.getDirectoryHandle(sd.folder, { create: true });
  const saved = store.get(`saved:${slug}`, {});
  const todo = unsaved(slug, sd);
  for (const [i, c] of todo.entries()) {
    onProgress(i + 1, todo.length);
    const res = await fetch(c.audio.url);
    if (!res.ok) throw new Error(`Chapter ${c.number} did not download: ${res.status} ${res.statusText}`);
    const out = await (await folder.getFileHandle(c.save_name, { create: true })).createWritable();
    await out.write(await res.blob());
    await out.close();
    const old = saved[c.number]?.name;
    if (old && old !== c.save_name) await folder.removeEntry(old).catch(() => null);
    saved[c.number] = { mark: saveMark(c), name: c.save_name };
    store.set(`saved:${slug}`, saved);
  }
  return todo.length;
}

// State and routing

const S = {
  route: { view: "library" },
  state: null,
  data: {},
  sel: {},
  usel: {},
  qsel: new Set(),
  filter: {},
  imports: {},
  chTab: store.get("chTab", "script"),
  spk: null,
  bibleQ: "",
  bibleImp: "all",
  namesAll: false,
  namePicks: {},
  pronEdit: null,
  pronDraft: {},
  sig: "",
  allHistory: false,
  stale: new Set(),
  told: new Set(),
  fetched: null,
  folds: {},
  finished: "all",
  bibleText: false,
  bibleArt: "all",
};

const selFor = (slug) => (S.sel[slug] ||= new Set());
const uselFor = (slug) => (S.usel[slug] ||= new Set());

function parseRoute() {
  const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  if (parts[0] === "jobs") return { view: "jobs" };
  if (parts[0] === "s" && parts[1]) {
    if (parts[2] === "c" && parts[3]) return { view: "chapter", slug: parts[1], n: Number(parts[3]) };
    return { view: "serial", slug: parts[1], tab: ["cast", "bible", "names"].includes(parts[2]) ? parts[2] : "chapters" };
  }
  return { view: "library" };
}

function routeKey(r) {
  if (r.view === "chapter") return `ch:${r.slug}:${r.n}`;
  if (r.view === "serial") return `s:${r.slug}:${r.tab}`;
  return r.view;
}

async function fetchFor(r, signal) {
  if (r.view === "library") return get("/api/serials", signal);
  if (r.view === "jobs") return {};
  if (r.view === "chapter") return get(`/api/serials/${r.slug}/chapters/${r.n}`, signal);
  const base = `/api/serials/${r.slug}`;
  const extra = r.tab === "cast" ? get(`${base}/voices`, signal) : r.tab === "bible" ? get(`${base}/bible`, signal)
    : r.tab === "names" ? get(`${base}/names`, signal) : null;
  const [serial, more] = await Promise.all([get(base, signal), extra]);
  return { serial, extra: more };
}

let showToken = 0;
// The page that is being fetched, and whether it is owed one more fetch when that one ends
const LOAD = { key: null, again: false, ctl: null };
const KEEP_PAGES = 12;

// Keeps a fetched page, and drops the pages that were fetched longest ago.
function keepPage(key, data) {
  delete S.data[key];
  S.data[key] = data;
  for (const old of Object.keys(S.data)) {
    if (Object.keys(S.data).length <= KEEP_PAGES) break;
    if (old !== key) { delete S.data[old]; S.stale.delete(old); }
  }
}

function setView(html) {
  $("#view").innerHTML = html;
  PAINTED.key = null;
}

// Shows the page the address names. With refresh, fetches the page that is shown again, once at a time: a
// refresh that comes while a fetch is under way is answered by one more fetch when that one ends.
async function show(refresh = false) {
  const r = parseRoute();
  const key = routeKey(r);
  if (refresh && LOAD.key === key) {
    LOAD.again = true;
    return;
  }
  if (key !== routeKey(S.route)) {
    S.spk = null;
    OPEN.clear();
    BUILT.clear();
    PAINTED.key = null;
    if (r.view === "serial" && r.tab === "chapters") delete S.folds[r.slug];
  }
  S.route = r;
  const token = ++showToken;
  if (LOAD.ctl) LOAD.ctl.abort();
  const ctl = new AbortController();
  Object.assign(LOAD, { key, again: false, ctl });
  $$("[data-nav]").forEach((a) => a.classList.toggle("on", a.dataset.nav === (r.view === "jobs" ? "jobs" : "library")));
  if (!refresh) {
    if (S.data[key]) paint();
    else setView(`<div class="empty">Loading…</div>`);
  }
  $("#view").classList.toggle("stale", S.stale.has(key));
  try {
    const data = await fetchFor(r, ctl.signal);
    if (token !== showToken) return;
    keepPage(key, data);
    S.told.delete(key);
    // the page stops being one from before a change when this data is on it, which a press can delay
    S.fetched = key;
    paint(true);
  } catch (e) {
    if (token !== showToken) return;
    if (!S.data[key]) setView(`<div class="notice bad">${esc(e.message)}</div>`);
    else if (S.stale.has(key) && !S.told.has(key)) {
      // the poll tries the fetch again, and one message is enough
      S.told.add(key);
      toast(`This page could not be fetched again, so it is tried again: ${e.message}`, true);
    }
  } finally {
    if (token === showToken) {
      LOAD.key = null;
      if (LOAD.again) show(true);
    }
  }
}

// The keys of the details that are open on the page that is shown. A key stays while the body that holds its
// details is not built.
const OPEN = new Set();
// The keys of the details whose body has been built on the page that is shown
const BUILT = new Set();
// What builds the body of each details whose body is built when it opens. Each paint sets them anew.
const LAZY = new Map();
// What the last paint wrote, so a paint that would write the same again is skipped
const PAINTED = { key: null, html: null };
// A paint that the poll or a fetch asks for waits while a finger or the mouse is down in the view, and a moment
// after, so it can't take a button from under a tap.
const HOLD = { down: 0, until: 0, owed: false, timer: null, selected: 0 };
const HOLD_AFTER = 400;
const HOLD_LONGEST = 10000;
const HOLD_SELECTED = 20000;

function holding() {
  if (Date.now() - HOLD.down < HOLD_LONGEST || Date.now() < HOLD.until) return true;
  // selected text is kept long enough to copy it, and not for as long as it stays selected
  const sel = getSelection();
  return !!sel && !sel.isCollapsed && $("#view").contains(sel.anchorNode) && Date.now() - HOLD.selected < HOLD_SELECTED;
}

// The body of a details, which is built when the details first opens. From then on every paint writes it, open or
// closed, so a closed body has the page's newest data and keeps what was typed into it.
function lazyBody(key, fn, cls = "body") {
  LAZY.set(key, fn);
  if (!OPEN.has(key) && !BUILT.has(key)) return `<div class="${cls}" data-body></div>`;
  BUILT.add(key);
  return `<div class="${cls}" data-body data-built="1">${fn()}</div>`;
}

function buildBody(d) {
  const body = d.querySelector(":scope > [data-body]");
  const fn = LAZY.get(d.dataset.key);
  if (!body || !fn || body.dataset.built || !d.isConnected) return;
  body.innerHTML = fn();
  body.dataset.built = "1";
  BUILT.add(d.dataset.key);
  $$("details[data-key]", body).forEach((x) => { x.open = OPEN.has(x.dataset.key); });
  $$("[data-act=expand][data-key]", body).forEach((x) => x.classList.toggle("open", OPEN.has(x.dataset.key)));
  applyFilters();
  markPlaying();
}

// Writes the page from its data. A soft paint is one nobody on the page asked for: it waits for a press to end,
// and it writes nothing when the page would come out the same.
function paint(soft = false) {
  const r = S.route;
  const key = routeKey(r);
  const data = S.data[key];
  if (!data) return;
  if (soft && holding()) {
    HOLD.owed = true;
    renderHeader();
    return;
  }
  HOLD.owed = false;
  const view = $("#view");
  // until this page's first paint the view holds what was written for another page
  for (const d of PAINTED.key === key ? $$("details[data-key]", view) : []) {
    if (d.open) OPEN.add(d.dataset.key);
    else OPEN.delete(d.dataset.key);
  }
  LAZY.clear();
  const html = VIEWS[r.view](data, r);
  if (S.fetched === key) {
    S.fetched = null;
    S.stale.delete(key);
    view.classList.remove("stale");
  }
  if (soft && PAINTED.key === key && PAINTED.html === html) {
    updateLive();
    return;
  }
  const focus = document.activeElement && view.contains(document.activeElement) ? document.activeElement : null;
  const focusId = focus && focus.id;
  const caret = focus && "selectionStart" in focus ? focus.selectionStart : null;
  const typed = $$("input[id], select[id], textarea[id]", view).filter((el) => el.type !== "file")
    .map((el) => [el.id, el.type === "checkbox" ? el.checked : el.value]);
  view.innerHTML = html;
  Object.assign(PAINTED, { key, html });
  for (const [id, value] of typed) {
    const el = document.getElementById(id);
    if (!el || !view.contains(el)) continue;
    if (el.type === "checkbox") el.checked = value;
    else el.value = value;
  }
  $$("details[data-key]", view).forEach((d) => { d.open = OPEN.has(d.dataset.key); });
  if (focusId) {
    const el = document.getElementById(focusId);
    if (el) {
      el.focus();
      if (caret != null) {
        try { el.setSelectionRange(caret, caret); } catch (e) { /* not a text field */ }
      }
    }
  }
  applyFilters();
  updateLive();
  markPlaying();
}

// Live state

async function poll() {
  const lost = !!S.stateError;
  try {
    S.state = await get(`/api/state?slim=1${S.allHistory ? "&all=1" : ""}`);
    S.stateError = null;
  } catch (e) {
    S.stateError = e.message;
  }
  if (S.state) {
    const sig = S.state.jobs.filter((j) => j.status !== "queued").map((j) => j.id + j.status).join()
      + "|" + S.state.external.map((e) => `${e.pid}`).join();
    const first = !S.sig;
    // the app was away, so the page may have missed a change
    const changed = (S.sig && sig !== S.sig) || (lost && !S.stateError);
    S.sig = sig;
    if (first && S.route.view !== "jobs") paint(true);
    if (changed) {
      // A page that was fetched before the change is shown at once on the next visit and fetched again.
      const current = routeKey(S.route);
      for (const key of Object.keys(S.data)) if (key !== current && key !== "jobs") S.stale.add(key);
      if (S.route.view !== "jobs") show(true);
    } else if (S.stale.has(routeKey(S.route)) && !LOAD.key) {
      // the fetch of a page that is shown from before a change failed, so each poll tries it again
      show(true);
    }
  }
  // a repaint would take the dragged rows from under the pointer
  if (S.route.view === "jobs") { if (!DRAG.ids) paint(true); else renderHeader(); }
  else if (HOLD.owed) paint(true);
  else updateLive();
}

let pollTimer = null;
function schedulePoll() {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(async () => {
    await poll();
    schedulePoll();
  }, document.hidden ? 15000 : 3000);
}

function activeJobs(slug, n, kind) {
  if (!S.state) return [];
  return S.state.jobs.filter((j) => (j.status === "running" || j.status === "queued") && j.slug === slug
    && (n == null || (j.meta?.chapters || []).includes(n)) && (!kind || j.kind === kind));
}

function externalFor(slug, n) {
  return S.state ? S.state.external.find((e) => e.slug === slug && e.chapter === n) : null;
}

function chapterBusy(slug, n, kind) {
  const ext = externalFor(slug, n);
  return activeJobs(slug, n, kind).length > 0 || (!!ext && (!kind || ext.kind === kind));
}

// The queued jobs that need the job with this id, directly or through other queued jobs. They are skipped when it
// doesn't end well.
function needing(id) {
  const queued = (S.state?.jobs || []).filter((j) => j.status === "queued");
  const out = new Set([id]);
  for (let grew = true; grew;) {
    grew = false;
    for (const j of queued) {
      if (!out.has(j.id) && (j.needs || []).some((n) => out.has(n))) {
        out.add(j.id);
        grew = true;
      }
    }
  }
  out.delete(id);
  return queued.filter((j) => out.has(j.id));
}

function progressBits(p) {
  const pct = p && p.fraction != null ? Math.round(p.fraction * 100) : null;
  return { pct, eta: p && p.eta ? `${span(p.eta)} left` : "" };
}

function liveHTML(slug, n) {
  if (!S.state) return "";
  const ext = externalFor(slug, n);
  const run = activeJobs(slug, n).find((j) => j.status === "running");
  const queued = activeJobs(slug, n).filter((j) => j.status === "queued");
  let html = "";
  const active = run || ext;
  if (active) {
    const label = run ? run.title.split(" · ")[0] : `${cap(ext.kind)}, outside the app`;
    const { pct, eta } = progressBits(active.progress);
    html += `<small>${esc(label)}${pct != null ? ` ${pct}%` : ""}${eta ? ` · ${eta}` : ""}</small>`
      + `<div class="bar${pct == null ? " indet" : ""}"><i style="width:${pct ?? 0}%"></i></div>`;
  }
  if (queued.length) {
    const end = queued.every((j) => j.end_in != null) ? Math.max(...queued.map((j) => j.end_in)) : null;
    html += `<small class="muted">queued: ${esc(queued.map((j) => j.title.split(" · ")[0].toLowerCase()).join(", "))}`
      + `${end != null ? `, done about ${esc(clockIn(end))}` : ""}</small>`;
  }
  return html;
}

function updateLive() {
  $$("[data-live]").forEach((el) => {
    const [slug, n] = el.dataset.live.split(":");
    el.innerHTML = liveHTML(slug, Number(n));
  });
  renderHeader();
}

function renderHeader() {
  const a = $("#activity");
  const st = S.state;
  // an app that runs older code sends no tick, and says nothing here
  const tick = !S.stateError && st?.tick;
  const alerts = S.stateError ? [] : [...(st?.notices || [])];
  if (tick && tick.error) {
    alerts.unshift(`The app's job loop failed on its last pass${tick.age > 30 ? `, and has not completed one for ${span(tick.age)}` : ""}: ${tick.error}`);
  } else if (tick && tick.age > 30) {
    alerts.unshift(`The app's job loop has not completed a pass for ${span(tick.age)}. Queued jobs are not started until it does.`);
  }
  const alertHTML = alerts.map((t) => `<div>${esc(t)}</div>`).join("");
  if ($("#alert").innerHTML !== alertHTML) $("#alert").innerHTML = alertHTML;
  $("#alert").hidden = !alerts.length;
  if (!st) {
    a.innerHTML = `<span class="dot down"></span><span class="txt">${S.stateError ? "web app not reachable" : "connecting…"}</span>`;
    return;
  }
  const run = st.jobs.filter((j) => j.status === "running");
  const ext = st.external.filter((e) => e.kind !== "script");
  const queued = st.jobs.filter((j) => j.status === "queued").length;
  const qc = $("#queue-count");
  qc.hidden = !queued;
  qc.textContent = queued;
  // The jobs that failed since the Jobs page was last looked at
  if (S.route.view === "jobs" && !document.hidden) store.set("jobsSeen", Date.now());
  const seen = store.get("jobsSeen", 0);
  const failed = st.jobs.filter((j) => FAILED.has(j.status) && Date.parse(j.finished || j.created) > seen).length;
  $("#fail-count").hidden = !failed;
  $("#fail-count").textContent = failed;
  let text, p = null;
  if (run.length) {
    text = run[0].title;
    p = run[0].progress;
  } else if (ext.length) {
    text = `${cap(ext[0].kind)}${ext[0].chapter ? ` ch ${ext[0].chapter}` : ""}, outside the app`;
    p = ext[0].progress;
  } else if (st.external.length) {
    text = "A pipeline script is running";
  } else {
    text = queued ? `${queued} queued${st.paused ? ", on hold" : ""}` : "Idle";
  }
  const { pct, eta } = progressBits(p);
  if (pct != null) text += ` · ${pct}%`;
  if (eta) text += ` · ${eta}`;
  const bk = st.mirror?.backup;
  const pb = st.mirror?.publish;
  if (bk && !bk.ok) text += " · backup failing";
  if (pb && !pb.ok) text += " · audiobook folders failing";
  const held = st.executor === "nomad" ? (st.workers || []).filter((w) => w.held).length : 0;
  if (held) text += ` · ${plural(held, "node")} on hold`;
  if (S.stateError) text = "web app not reachable";
  const c = st.comfy || {};
  const cluster = st.executor === "nomad";
  const ready = cluster ? (st.workers || []).filter((w) => w.ready) : [];
  const up = cluster ? Boolean(st.nomad?.up && ready.length) : c.up;
  const dot = S.stateError ? "down" : run.length || ext.length ? "busy" : up ? "up" : "down";
  const onHold = cluster ? (st.workers || []).filter((w) => w.held).map((w) => w.name).join(", ") : "";
  a.title = cluster
    ? (st.nomad?.up ? `Workers ready: ${ready.map((w) => w.name).join(", ") || "none"}${onHold ? ` (on hold: ${onHold})` : ""}` : "Nomad is not reachable")
    : c.up ? `ComfyUI ${c.version || ""} is up. RAM free ${gb(c.ram_free)}.` : "ComfyUI is not reachable";
  if (bk) a.title += ` Last backup: ${bk.last ? when(bk.last) : "none yet"}${bk.ok ? "" : ` (${bk.error})`}.`;
  if (pb && !pb.ok) a.title += ` Audiobook folders: ${pb.errors.join(", ")}.`;
  a.innerHTML = `<span class="dot ${dot}"></span><span class="txt">${esc(text)}</span>`
    + (pct != null ? `<div class="bar hide-sm"><i style="width:${pct}%"></i></div>` : "");
}

// Player

const P = { audio: null, url: null, resume: false, lastSave: 0 };

function initPlayer() {
  const a = (P.audio = $("#pl-audio"));
  const rate = store.get("rate", 1);
  $("#pl-rate").value = String(rate);
  $("#pl-rate").addEventListener("change", (e) => {
    a.playbackRate = Number(e.target.value);
    store.set("rate", Number(e.target.value));
  });
  a.addEventListener("loadedmetadata", () => { a.playbackRate = Number($("#pl-rate").value); });
  a.addEventListener("timeupdate", () => savePos(false));
  a.addEventListener("pause", () => { savePos(true); markPlaying(); });
  a.addEventListener("play", markPlaying);
  a.addEventListener("ended", () => {
    if (P.resume) store.set(`pos:${P.url}`, 0);
    const ch = P.resume && chapterOf(P.url);
    if (ch) store.set(`last:${ch.slug}`, { ...store.get(`last:${ch.slug}`, {}), n: ch.n, done: true });
    markPlaying();
  });
  if ("mediaSession" in navigator) {
    navigator.mediaSession.setActionHandler("seekbackward", () => { a.currentTime = Math.max(0, a.currentTime - 15); });
    navigator.mediaSession.setActionHandler("seekforward", () => { a.currentTime += 30; });
  }
}

// The serial and the chapter whose audio an address names, or null for any other clip.
function chapterOf(url) {
  const m = String(url).match(/^\/media\/lib\/([^/]+)\/audio\/ch(\d+)\./);
  return m ? { slug: decodeURIComponent(m[1]), n: Number(m[2]) } : null;
}

function savePos(force) {
  if (!P.resume || !P.url) return;
  const now = Date.now();
  if (!force && now - P.lastSave < 4000) return;
  P.lastSave = now;
  store.set(`pos:${P.url}`, Math.floor(P.audio.currentTime));
}

function play(url, title, resume, artist) {
  const a = P.audio;
  if (P.url === url) {
    if (a.paused) a.play().catch((e) => toast(`Could not play: ${e.message}`, true));
    else a.pause();
    return;
  }
  savePos(true);
  P.url = url;
  P.resume = resume;
  const ch = resume && chapterOf(url);
  if (ch) store.set(`last:${ch.slug}`, { n: ch.n, url, title, artist });
  $("#pl-title").textContent = title;
  $("#player").hidden = false;
  document.body.classList.add("playing");
  a.src = url;
  const pos = resume ? store.get(`pos:${url}`, 0) : 0;
  if (pos > 5) {
    a.addEventListener("loadedmetadata", () => {
      if (!a.duration || pos < a.duration - 10) a.currentTime = pos;
    }, { once: true });
  }
  a.play().catch((e) => toast(`Could not play: ${e.message}`, true));
  if ("mediaSession" in navigator && window.MediaMetadata) {
    navigator.mediaSession.metadata = new MediaMetadata({ title, artist: artist || "Serial Audio" });
  }
  markPlaying();
}

function markPlaying() {
  $$("[data-act=play]").forEach((b) => {
    const on = b.dataset.url === P.url && P.audio && !P.audio.paused;
    b.classList.toggle("on", on);
    if (b.classList.contains("play") || b.classList.contains("bigplay")) b.innerHTML = on ? PAUSE_SVG : PLAY_SVG;
  });
}

function playBtn(url, title, resume = false, big = false, artist = "") {
  return `<button type="button" class="${big ? "bigplay" : "play"}" data-act="play" data-url="${esc(url)}" data-title="${esc(title)}"`
    + ` data-artist="${esc(artist)}" data-resume="${resume ? 1 : 0}" aria-label="Play ${esc(title)}">${PLAY_SVG}</button>`;
}

// Dialogs

// submit is the text of the one submit button, or a list of [value, label, class] for several. onSubmit gets the
// form and the value of the button that was pressed.
function openDialog({ title, body, submit, onSubmit, onInput, wide, cancel = "Cancel" }) {
  const submits = Array.isArray(submit) ? submit : [["", submit, "primary"]];
  const dlg = $("#dlg");
  dlg.classList.toggle("wide", !!wide);
  $("#dlg-title").textContent = title;
  $("#dlg-body").innerHTML = body;
  $("#dlg-foot").innerHTML = `<span class="grow" id="dlg-note"></span>`
    + `<button type="button" data-act="dlg-close">${esc(cancel)}</button>`
    + submits.map(([value, label, cls], i) => `<button type="submit" class="${cls || ""}" value="${esc(value)}"`
      + `${i === submits.length - 1 ? ` id="dlg-submit"` : ""}>${esc(label)}</button>`).join("");
  const form = $("#dlg-form");
  form.onsubmit = async (e) => {
    e.preventDefault();
    const btns = $$("#dlg-foot button[type=submit]");
    btns.forEach((b) => { b.disabled = true; });
    try {
      if ((await onSubmit(form, e.submitter ? e.submitter.value : "")) !== false) dlg.close();
    } catch (err) {
      toast(err.message, true);
    } finally {
      btns.forEach((b) => { b.disabled = false; });
    }
  };
  form.oninput = onInput ? () => onInput(form) : null;
  dlg.showModal();
  if (onInput) onInput(form);
}

const field = (form, name) => form.elements[name];
const checked = (form, name) => !!(field(form, name) && field(form, name).checked);
const num = (form, name) => Number(field(form, name).value);

function llmFields() {
  const saved = store.get("llm", { backend: "auto", model: "opus", on_limit: "api", effort: "" });
  return `<details class="more"><summary>LLM settings</summary><div class="fields">
    <label class="field"><span>Backend</span><select name="backend">${options(["auto", "subscription", "api"], saved.backend)}</select></label>
    <label class="field"><span>Model</span><select name="model">${options(["opus", "sonnet", "haiku"], saved.model)}</select></label>
    <label class="field"><span>At the subscription limit</span><select name="on_limit">${options([["api", "fall back to the API"], ["wait", "wait for the reset"], ["fail", "fail"]], saved.on_limit)}</select></label>
    <label class="field"><span>Effort</span><select name="effort">${options([["", "default"], "low", "medium", "high", "xhigh", "max"], saved.effort)}</select></label>
  </div></details>`;
}

function llmParams(form, remember = false) {
  const p = {
    backend: field(form, "backend").value, model: field(form, "model").value,
    on_limit: field(form, "on_limit").value, effort: field(form, "effort").value || undefined,
  };
  if (remember) store.set("llm", { ...p, effort: p.effort || "" });
  return p;
}

function storedLLM() {
  const saved = store.get("llm", { backend: "auto", model: "opus", on_limit: "api", effort: "" });
  return { backend: saved.backend, model: saved.model, on_limit: saved.on_limit, effort: saved.effort || undefined };
}

// Log viewer

const L = { id: null, offset: 0, timer: null };

async function openLog(id, title) {
  clearTimeout(L.timer);
  L.id = id;
  L.offset = 0;
  $("#log-title").textContent = title;
  $("#log-text").textContent = "";
  $("#logdlg").showModal();
  await pullLog(true);
}

async function pullLog(first = false) {
  if (!L.id) return;
  const id = L.id;
  try {
    const r = await get(`/api/jobs/${id}/log?offset=${first ? -200000 : L.offset}`);
    if (id !== L.id) return;
    const pre = $("#log-text");
    pre.textContent += r.text;
    L.offset = r.offset;
    if ($("#log-follow").checked) pre.scrollTop = pre.scrollHeight;
    if (!r.finished || r.text) L.timer = setTimeout(() => pullLog(false), 2000);
  } catch (e) {
    toast(e.message, true);
  }
}

function closeLog() {
  L.id = null;
  clearTimeout(L.timer);
  $("#logdlg").close();
}

// Library

const VIEWS = {};

VIEWS.library = (d) => {
  document.title = "Library · Serial Audio";
  const cards = d.serials.map((s) => {
    const total = Math.max(1, s.on_disk || 0);
    const seg = STATUSES.map((st) => (s.status[st]
      ? `<i class="${st}" style="width:${(s.status[st] / total) * 100}%" title="${st}: ${s.status[st]}"></i>` : "")).join("");
    const legend = STATUSES.filter((st) => s.status[st]).map((st) => `<span><i class="${st}"></i>${s.status[st]} ${st}</span>`).join("");
    // The chapter last played on this device. The one after a chapter that ended is only known on the serial's page.
    const last = store.get(`last:${s.slug}`, null);
    const pos = last && last.url ? store.get(`pos:${last.url}`, 0) : 0;
    const going = last && last.url && !last.done ? `<div class="card-continue">${playBtn(last.url, last.title, true, false, s.title)}
        <a class="grow" href="#/s/${esc(s.slug)}/c/${esc(last.n)}">Continue chapter ${esc(last.n)}</a>${pos > 5 ? `<span class="resume nowrap">at ${clock(pos)}</span>` : ""}</div>` : "";
    return `<div class="panel card"><a class="card-link" href="#/s/${esc(s.slug)}">
      <h2>${esc(s.title)}</h2>
      <div class="sub small">${esc([s.subtitle, s.author].filter(Boolean).join(" · "))}</div>
      <div class="segbar">${seg}</div>
      <div class="legend">${legend}</div>
      <div class="stats" style="margin-top:14px">
        <div class="stat"><b>${s.on_disk}</b><span>chapters on disk${s.known ? ` of ${s.known}` : ""}</span></div>
        <div class="stat"><b>${hours(s.audio_seconds)}</b><span>of audio</span></div>
        ${s.voices_pending ? `<div class="stat"><b>${s.voices_pending}</b><span>voices to review</span></div>` : ""}
      </div>
    </a>${going}</div>`;
  }).join("");
  return `<div class="page-head"><div><h1>Library</h1>
      <div class="sub">Serials, their chapters on the way to audio, and the voices that read them.</div></div></div>
    <div class="cards">${cards || `<div class="panel empty">No serials yet. Add one below.</div>`}</div>
    <div class="section-head"><h2>Add a serial</h2></div>
    <div class="panel pad stack">
      <div class="fields">
        <label class="field grow"><span>Royal Road fiction URL or id</span><input type="text" id="rr-url" placeholder="https://www.royalroad.com/fiction/12345/..."></label>
        <label class="field"><span>Slug (optional)</span><input type="text" id="rr-slug" placeholder="from the title"></label>
        <label class="field"><span>Fetch now</span><select id="rr-chapters">${options([["none", "the index only"], ["1", "chapter 1"], ["all", "every chapter"]], "1")}</select></label>
        <button class="primary" data-act="add-rr">Add</button>
      </div>
      <div class="fields">
        <label class="field grow"><span>EPUB file${S.epubFile ? `: ${esc(S.epubFile.name)}` : ""}</span><input type="file" id="epub-file" accept=".epub" data-change="epub-pick"></label>
        <label class="field"><span>Slug (optional)</span><input type="text" id="epub-slug" placeholder="from the title"></label>
        <button data-act="add-epub">Upload and add</button>
      </div>
    </div>`;
};

// Serial

VIEWS.serial = (d, r) => {
  const sd = d.serial;
  document.title = `${sd.title} · Serial Audio`;
  let body;
  if (r.tab === "cast") body = castTab(sd, d.extra, r.slug);
  else if (r.tab === "bible") body = bibleTab(d.extra);
  else if (r.tab === "names") body = namesTab(d.extra, sd, r.slug);
  else body = chaptersTab(sd, r.slug);
  return serialHead(sd, r.tab) + body;
};

function serialHead(sd, tab) {
  const s = sd.serial;
  const src = s.source || {};
  const rendered = sd.chapters.filter((c) => c.status === "rendered");
  const secs = rendered.reduce((t, c) => t + (c.audio?.seconds || 0), 0);
  const nar = s.narration?.point_of_view ? s.narration.point_of_view.replace("_", " ") : "";
  const sub = [s.short_title && s.title, s.subtitle, s.author, nar && `${nar} narration`].filter(Boolean).map(esc).join(" · ");
  const tabLink = (name, label, extra = "") => `<a href="#/s/${esc(s.slug)}${name === "chapters" ? "" : "/" + name}" class="${tab === name ? "on" : ""}">${label}${extra}</a>`;
  return `<div class="crumbs"><a href="#/">Library</a></div>
    <div class="page-head">
      <div><h1>${esc(sd.title)}</h1><div class="sub">${sub}${src.url ? ` · <a href="${esc(src.url)}" target="_blank" rel="noopener">source</a>` : ""}
        <button class="sm ghost" data-act="short-title">Short title…</button></div></div>
      <div class="stats">
        <div class="stat"><b>${sd.chapters.length}</b><span>on disk${s.chapters ? ` of ${s.chapters}` : ""}</span></div>
        <div class="stat"><b>${rendered.length}</b><span>rendered</span></div>
        <div class="stat"><b>${hours(secs)}</b><span>of audio</span></div>
      </div>
    </div>
    <nav class="tabs">
      ${tabLink("chapters", "Chapters")}
      ${tabLink("cast", "Cast", sd.voices_pending ? ` <span class="count" title="voices to review">${sd.voices_pending}</span>` : "")}
      ${tabLink("bible", "Bible", ` <span class="muted small">${sd.characters}</span>`)}
      ${tabLink("names", "Names")}
    </nav>`;
}

function openShortTitle(sd, slug) {
  const s = sd.serial;
  openDialog({
    title: "Short title",
    body: `<p class="small muted">A shorter name for this serial. The app shows it in place of the title, a downloaded chapter has it in its file name, and the folder of the chapters saved to a device is named after it. Leave it empty to go by the title again.</p>
      <label class="field"><span>Short title</span><input type="text" name="short" value="${esc(s.short_title || "")}" autocomplete="off"></label>
      <p class="small muted">Title: ${esc(s.title)}</p>`,
    submit: "Queue",
    onSubmit: async (form) => {
      const short = field(form, "short").value.trim();
      if (short === (s.short_title || "")) return;
      await queue([{ kind: "short-title", params: short ? { slug, short_title: short } : { slug, clear: true } }]);
    },
  });
}

// The chapter to go on with: the one last played on this device, the one after it when that one ended, or without
// a record the last chapter that was started. null when there is none.
function continueAt(sd, slug) {
  const heard = sd.chapters.filter((c) => c.audio);
  const last = store.get(`last:${slug}`, null);
  let c = null;
  if (last) {
    c = last.done ? heard.find((x) => x.number > last.n) : heard.find((x) => x.number === last.n);
  } else {
    const n = listeningAt(sd);
    c = n ? heard.find((x) => x.number === n) : null;
  }
  return c ? { c, pos: store.get(`pos:${c.audio.url}`, 0) } : null;
}

// The volumes that are folded in a serial's chapter list. A volume starts folded when every chapter of it is
// rendered, unless it is the last one or has the chapter to go on with. That is decided once a visit, so a volume
// doesn't fold while it is looked at, and a volume that was opened or folded by hand stays as it was left.
function foldsFor(sd, slug) {
  if (S.folds[slug]) return S.folds[slug];
  const byHand = store.get(`folds:${slug}`, {});
  const at = continueAt(sd, slug);
  const parts = new Map();
  for (const c of sd.chapters) {
    if (!c.part_title) continue;
    const part = String(c.part);
    if (!parts.has(part)) parts.set(part, []);
    parts.get(part).push(c);
  }
  const last = [...parts.keys()].pop();
  const folds = new Set();
  for (const [part, chapters] of parts) {
    const whole = chapters.every((c) => c.status === "rendered") && part !== last
      && !(at && chapters.includes(at.c));
    if (part in byHand ? byHand[part] : whole) folds.add(part);
  }
  S.folds[slug] = folds;
  return folds;
}

// The chapters the list shows: those of the status filter, without the unselected ones of a folded volume.
function shownChapters(sd, slug) {
  const f = S.filter[slug] || "all";
  if (f !== "all") return sd.chapters.filter((c) => c.status === f);
  const folds = foldsFor(sd, slug);
  const sel = selFor(slug);
  return sd.chapters.filter((c) => !c.part_title || !folds.has(String(c.part)) || sel.has(c.number));
}

function continueBar(sd, slug) {
  const at = continueAt(sd, slug);
  if (!at) return "";
  const { c, pos } = at;
  const title = `${c.label}: ${c.title}`;
  return `<div class="panel pad continue">${playBtn(c.audio.url, title, true, false, sd.title)}
      <div class="grow"><div class="small muted">Continue</div>
        <a href="#/s/${esc(slug)}/c/${c.number}">${c.number}. ${esc(c.title || c.label)}</a>${pos > 5 ? ` <span class="resume nowrap">at ${clock(pos)}</span>` : ""}</div>
      <button class="sm ghost" data-act="ch-jump" data-n="${c.number}">Show in the list</button></div>`;
}

function chaptersTab(sd, slug) {
  const sel = selFor(slug);
  const f = S.filter[slug] || "all";
  const counts = {};
  for (const c of sd.chapters) counts[c.status] = (counts[c.status] || 0) + 1;
  const rows = shownChapters(sd, slug);
  const folds = f === "all" ? foldsFor(sd, slug) : new Set();
  const shown = new Set(rows);
  let lastPart = null;
  let html = "";
  for (const c of sd.chapters) {
    if (c.part_title && c.part !== lastPart && (f === "all" || shown.has(c))) {
      lastPart = c.part;
      const all = sd.chapters.filter((x) => x.part === c.part);
      const done = all.filter((x) => x.status === "rendered");
      const facts = `ch ${all[0].number} to ${all[all.length - 1].number} · ${done.length === all.length ? "all rendered" : `${done.length} of ${all.length} rendered`}`
        + ` · ${hours(done.reduce((t, x) => t + (x.audio?.seconds || 0), 0))}`;
      html += f !== "all" ? `<tr class="part"><td colspan="7">${esc(c.part_title)}</td></tr>`
        : `<tr class="part"><td colspan="7"><button type="button" class="fold" data-act="part" data-part="${esc(c.part)}" aria-expanded="${!folds.has(String(c.part))}">`
          + `<span class="mark">${folds.has(String(c.part)) ? "▸" : "▾"}</span><span>${esc(c.part_title)} <span class="facts-line">· ${esc(facts)}</span></span></button></td></tr>`;
    }
    if (shown.has(c)) html += chapterRow(c, slug, sel, sd.title);
  }
  const allOn = rows.length > 0 && rows.every((c) => sel.has(c.number));
  const filters = ["all", ...STATUSES].map((st) => `<button class="${f === st ? "on" : ""}" data-act="filter" data-status="${st}">${st}${st === "all" ? "" : ` ${counts[st] || 0}`}</button>`).join("");
  const fresh = canSaveToFolder ? unsaved(slug, sd).length : 0;
  const moving = canSaveToFolder && savedElsewhere(slug, sd);
  const saveBtn = canSaveToFolder && sd.chapters.some((c) => c.audio)
    ? `<button class="sm ghost" data-act="save-folder" ${fresh || moving ? "" : "disabled"} title="Write the rendered chapters into a folder on this device, for an audiobook player that reads one folder per book">${fresh ? `Save ${fresh} to this device` : moving ? "Rename the folder on this device" : "All saved to this device"}</button>` : "";
  return `${continueBar(sd, slug)}<div class="panel">
      <div class="toolbar">
        <label class="inline"><input type="checkbox" data-change="sel-all" ${allOn ? "checked" : ""} aria-label="Select all shown"> <span class="small">${sel.size ? `${sel.size} selected` : "Select"}</span></label>
        <button class="sm ghost" data-act="sel-next" data-count="5">Next 5 to render</button>
        ${sel.size ? `<button class="sm ghost" data-act="sel-none">Clear</button>` : ""}
        ${saveBtn}
        <span class="grow"></span>
        <div class="filters">${filters}</div>
        <button class="primary" data-act="process" ${sel.size ? "" : "disabled"}>Process…</button>
      </div>
      <div class="table-wrap"><table class="list">
        <thead><tr><th></th><th class="hide-sm">#</th><th>Chapter</th><th class="hide-sm right">Words</th><th class="hide-sm">Status</th><th class="hide-sm right">Lines</th><th>Audio</th></tr></thead>
        <tbody>${html || `<tr><td colspan="7" class="empty">No chapters here.</td></tr>`}</tbody>
      </table></div>
    </div>
    ${addChapters(sd, slug)}`;
}

function chapterRow(c, slug, sel, serialTitle) {
  const hints = [];
  if (c.will_cast.length) hints.push(`<div class="hint warn">needs a voice: ${esc(c.will_cast.join(", "))}</div>`);
  if (c.unapproved.length) hints.push(`<div class="hint">not approved yet: ${esc(c.unapproved.join(", "))}</div>`);
  let audio = "";
  if (c.audio) {
    const pos = store.get(`pos:${c.audio.url}`, 0);
    const title = `${c.label}: ${c.title}`;
    audio = `<div class="audio-cell">${playBtn(c.audio.url, title, true, false, serialTitle)}`
      + `<span class="small nowrap">${clock(c.audio.seconds)}</span>`
      + (pos > 5 && pos < (c.audio.seconds || 0) - 10 ? `<span class="resume nowrap">at ${clock(pos)}</span>` : "")
      + `<a class="btn sm dl" href="${esc(downloadUrl(slug, c.number))}" download title="Download for offline listening" aria-label="Download ${esc(title)}">${DL_ICON}</a></div>`;
  } else {
    const next = chapterBusy(slug, c.number) ? null : NEXT[c.status];
    const est = c.estimate_minutes ? `<span class="muted small nowrap hide-sm">~${span(c.estimate_minutes * 60)}</span>` : "";
    audio = `<div class="audio-cell">${next ? `<button class="sm" data-act="next-step" data-n="${c.number}">${next.label}</button>` : ""}${est}</div>`;
  }
  return `<tr class="${sel.has(c.number) ? "sel" : ""}" data-row="${c.number}">
    <td><input type="checkbox" data-change="sel" data-n="${c.number}" ${sel.has(c.number) ? "checked" : ""} aria-label="Select chapter ${c.number}"></td>
    <td class="num hide-sm">${c.number}</td>
    <td class="ch-title"><a href="#/s/${esc(slug)}/c/${c.number}"><span class="show-sm muted">${c.number}. </span>${esc(c.title || c.label)}</a>${hints.join("")}
      <div class="show-sm">${c.status === "rendered" ? "" : `<span class="pill ${esc(c.status)}">${esc(c.status)}</span>`}<span class="live" data-live="${esc(slug)}:${c.number}"></span></div></td>
    <td class="num right hide-sm">${(c.words || 0).toLocaleString()}</td>
    <td class="hide-sm"><span class="pill ${esc(c.status)}">${esc(c.status)}</span><span class="live" data-live="${esc(slug)}:${c.number}"></span></td>
    <td class="num right hide-sm">${c.lines ?? ""}</td>
    <td>${audio}</td>
  </tr>`;
}

function addChapters(sd, slug) {
  if ((sd.serial.source || {}).type !== "royalroad") return "";
  const imports = S.imports[slug] || [];
  const next = sd.remote.slice(0, 5);
  const rows = imports.map((it, i) => `<tr>
      <td class="small">${esc(it.file.name)}</td>
      <td><input type="number" min="1" value="${it.n ?? ""}" data-change="import-n" data-i="${i}" data-slug="${esc(slug)}" aria-label="Chapter number"></td>
      <td class="small muted">${sd.chapters.some((c) => c.number === it.n) ? "already on disk" : ""}</td>
    </tr>`).join("");
  return `<div class="section-head"><h2>Add chapters</h2>
      <span class="muted small">${plural(sd.remote.length, "more chapter")} in the saved index${sd.index_checked ? `, last checked ${when(sd.index_checked)}` : ""}</span></div>
    <div class="panel pad stack">
      <div>
        <h3>Import saved pages</h3>
        <p class="muted small">Open a chapter on Royal Road in your browser, save the page, then pick the saved files here. The chapter number comes from the file name.</p>
        <input type="file" multiple accept=".htm,.html" data-change="import-pick" data-slug="${esc(slug)}">
        ${imports.length ? `<div class="table-wrap" style="margin-top:10px"><table class="list"><thead><tr><th>File</th><th>Chapter</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>
          <div class="row" style="margin-top:10px">
            <label class="inline small"><input type="checkbox" id="import-force"> replace chapter text already on disk</label>
            <label class="inline small" title="Queues the character pass, new voices, the screenplay and the render behind each import, with the Process dialog's defaults"><input type="checkbox" id="import-process" data-change="import-process"${store.get("importProcess", false) ? " checked" : ""}> process the chapters after import</label>
            <span class="grow"></span>
            <button class="ghost" data-act="import-clear" data-slug="${esc(slug)}">Clear</button>
            <button class="primary" data-act="import-go" data-slug="${esc(slug)}">Import ${plural(imports.length, "page")}</button>
          </div>` : ""}
      </div>
      ${next.length ? `<div><h3>Next on the site</h3><ul class="small" style="margin:6px 0 0;padding-left:18px">${next.map((c) => `<li><a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.title)}</a> <span class="muted">${esc(when(c.date))}</span></li>`).join("")}</ul></div>` : ""}
      <div>
        <h3>Fetch from the site</h3>
        <div class="row" style="margin-top:6px">
          <label class="inline small">the next <input type="number" id="fetch-limit" value="5" min="1" max="100"> new chapters</label>
          <button data-act="fetch-new" data-slug="${esc(slug)}">Fetch</button>
        </div>
        <p class="muted small">If the site refuses the request with HTTP 403, import saved pages instead.</p>
      </div>
    </div>`;
}

async function detectChapter(file) {
  const m = file.name.match(/chapter[\s_-]*(\d+)/i);
  if (m) return Number(m[1]);
  try {
    const head = await file.slice(0, 200000).text();
    const t = head.match(/<title>[^<]*?chapter\s*(\d+)/i);
    if (t) return Number(t[1]);
  } catch (e) {
    return null;
  }
  return null;
}

// Process dialog

async function voicesFor(slug) {
  const cached = S.data[`s:${slug}:cast`];
  // a cast since the page was fetched has moved the next free seed
  if (cached && cached.extra && !S.stale.has(`s:${slug}:cast`)) return cached.extra;
  return get(`/api/serials/${slug}/voices`);
}

async function nextCastSeed(slug) {
  try {
    return (await voicesFor(slug)).next_seed;
  } catch (e) {
    return 1000;
  }
}

// The fetched chapters before the last of `numbers` that are not among them. A character pass on `numbers` skips them.
function bibleGaps(sd, numbers) {
  return sd.chapters.filter((c) => c.status === "fetched" && c.number < numbers[numbers.length - 1] && !numbers.includes(c.number))
    .map((c) => c.number);
}

async function openProcess(slug) {
  const sd = S.data[routeKey(S.route)].serial;
  const sel = [...selFor(slug)].sort((a, b) => a - b);
  const rows = sd.chapters.filter((c) => sel.includes(c.number));
  const nextSeed = await nextCastSeed(slug);
  const needChars = rows.filter((c) => c.status === "fetched");
  const needScript = rows.filter((c) => c.status === "fetched" || c.status === "characters");
  const needRender = rows.filter((c) => c.status !== "rendered");
  const oldLooks = rows.filter((c) => c.status !== "fetched" && !c.looked);
  const castLikely = needChars.length > 0 || rows.some((c) => c.will_cast.length);
  const stage = (name, label, on, why, opts = "") => `<div class="stage" data-stage="${name}">
      <label class="inline"><input type="checkbox" name="do_${name}" ${on ? "checked" : ""}> ${label}</label>
      <div class="why">${why}</div>${opts ? `<div class="opts">${opts}</div>` : ""}</div>`;
  const body = `
    <p class="small muted">Chapters ${esc(rangeText(sel))}. ${S.state?.executor === "nomad"
      ? "Each chapter's jobs run in this order. A job waits only for the jobs it needs, so a chapter renders once its voices are cast and its screenplay is written. If a job fails, only the jobs that need it are skipped, and Run again on it brings them back."
      : "The jobs run one at a time, in this order. If one fails, the jobs that need it are skipped, and Run again on it brings them back."}</p>
    ${stage("characters", "Character pass", needChars.length, `${plural(needChars.length, "chapter")} still need it. It updates the bible with who appears.`,
      `<label class="inline"><input type="checkbox" name="redo_characters"> redo chapters that have one</label>`)}
    ${stage("cast", "Cast new voices", castLikely, "Designs a voice for each major or recurring character who has spoken and has none, after each chapter's character pass. Runs on a GPU node.",
      `<label class="inline">candidates <input type="number" name="candidates" value="3" min="1" max="12"></label>
       <label class="inline">first seed <input type="number" name="cast_seed" value="${nextSeed}" min="0"></label>`)}
    ${stage("looks", "Look pass", needChars.length, "Reads each chapter after its character pass for what its characters and places look like, for the images on the Bible tab. It is one more Claude pass a chapter, and nothing else waits for it.",
      `<label class="inline">model <select name="look_model">${options(["sonnet", "opus", "haiku"], "sonnet")}</select></label>
       <label class="inline"><input type="checkbox" name="looks_old"> also read the ${plural(oldLooks.length, "selected chapter")} with a character pass and no look pass</label>
       <label class="inline"><input type="checkbox" name="redo_looks"> redo chapters that have one</label>`)}
    ${stage("script", "Screenplay", needScript.length, `${plural(needScript.length, "chapter")} still need one.`,
      `<label class="inline"><input type="checkbox" name="redo_script"> redo chapters that have one</label>`)}
    ${stage("render", "Render", needRender.length, `${plural(needRender.length, "chapter")} have no audio yet. Runs ${engineLabel(sd.render_engine, sd.render_runner)}.`,
      `<label class="inline"><input type="checkbox" name="rerender"> re-render chapters that have audio</label>
       <label class="inline" title="Leave empty to keep each chapter's seed, so a render reuses its saved takes. A chapter without a Breeze render uses 1.">seed <input type="number" name="render_seed" value="" min="0" placeholder="same"></label>`)}
    <div id="proc-warn" class="stack"></div>
    ${llmFields()}`;
  openDialog({
    title: `Process ${plural(sel.length, "chapter")}`,
    body,
    submit: "Queue",
    onInput: (form) => {
      const jobs = buildProcess(form, rows, slug);
      for (const name of ["characters", "cast", "looks", "script", "render"]) {
        $(`[data-stage=${name}]`).classList.toggle("off", !checked(form, `do_${name}`));
      }
      const renders = jobs.filter((j) => j.kind === "render").map((j) => rows.find((c) => c.number === j.params.chapter));
      const mpl = sd.minutes_per_line || 0.5;
      const minutes = renders.reduce((t, c) => t + (c.lines || Math.round((c.words || 0) / 16)) * mpl, 0);
      $("#dlg-note").textContent = `${plural(jobs.length, "job")}${minutes ? `, rendering about ${span(minutes * 60)}` : ""}`;
      $("#dlg-submit").disabled = !jobs.length;
      const warn = [];
      const gaps = bibleGaps(sd, sel);
      if (checked(form, "do_characters") && gaps.length) {
        warn.push(`Chapter ${esc(rangeText(gaps))} ${gaps.length === 1 ? "has" : "have"} no character pass and ${gaps.length === 1 ? "is" : "are"} not selected. The bible for later chapters will miss ${gaps.length === 1 ? "its" : "their"} characters.`);
      }
      if (checked(form, "do_characters") && checked(form, "redo_characters") && rows.some((c) => c.status !== "fetched")) {
        warn.push("Redoing the character pass sets those chapters back to characters and adds their facts to the bible a second time.");
      }
      if (checked(form, "do_script") && checked(form, "redo_script") && rows.some((c) => c.status === "rendered")) {
        warn.push("Redoing the screenplay of a rendered chapter marks it as scripted until it is rendered again.");
      }
      const unapproved = [...new Set(renders.flatMap((c) => c.unapproved))];
      if (unapproved.length) warn.push(`These voices are not approved yet: ${esc(unapproved.join(", "))}. Listen on the Cast tab first if you care.`);
      $("#proc-warn").innerHTML = warn.map((w) => `<div class="notice warn">${w}</div>`).join("");
    },
    onSubmit: async (form) => {
      llmParams(form, true);
      await queue(buildProcess(form, rows, slug));
      selFor(slug).clear();
      paint();
    },
  });
}

function buildProcess(form, rows, slug) {
  return processJobs(slug, rows, {
    characters: checked(form, "do_characters"), redoCharacters: checked(form, "redo_characters"),
    cast: checked(form, "do_cast"), candidates: num(form, "candidates"), castSeed: num(form, "cast_seed"),
    looks: checked(form, "do_looks"), looksOld: checked(form, "looks_old"), redoLooks: checked(form, "redo_looks"),
    lookModel: field(form, "look_model").value,
    script: checked(form, "do_script"), redoScript: checked(form, "redo_script"),
    render: checked(form, "do_render"), rerender: checked(form, "rerender"),
    renderSeed: field(form, "render_seed").value === "" ? null : num(form, "render_seed"),
    llm: llmParams(form),
  });
}

// The jobs that take the chapters in rows through the stages switched on in o, in the order they run. A cast follows
// each character pass, and each is for everyone who needs a voice by then. A cast after the first names the chapter
// whose pass it follows, so the renders of earlier chapters don't wait for it. A look pass follows the character pass
// of its chapter, which says who is in the chapter. A chapter that has a character pass already is read only when
// o.looksOld or o.redoLooks asks for it, because each look pass costs Claude usage. A look pass without o.lookModel
// runs with the app's model for look passes.
function processJobs(slug, rows, o) {
  const jobs = [];
  let casts = 0;
  const cast = (n) => {
    if (!o.cast) return;
    jobs.push({ kind: "cast", params: { slug, candidates: o.candidates, seed: o.castSeed, ...o.llm, ...(casts ? { from_chapter: n } : {}) } });
    casts += 1;
  };
  const passes = (c) => o.characters && (c.status === "fetched" || o.redoCharacters);
  if (!rows.length || !passes(rows[0])) cast(null);
  for (const c of rows) {
    if (passes(c)) {
      jobs.push({ kind: "character-pass", params: { slug, chapters: String(c.number), redo: c.status !== "fetched", ...o.llm } });
      cast(c.number);
    }
    if (o.looks && (passes(c) || (c.status !== "fetched" && (c.looked ? o.redoLooks : o.looksOld)))) {
      jobs.push({ kind: "look-pass", params: { slug, chapters: String(c.number), redo: !!c.looked, ...o.llm, model: o.lookModel } });
    }
  }
  if (o.script) {
    for (const c of rows) {
      const done = c.status === "scripted" || c.status === "rendered";
      if (!done || o.redoScript) {
        jobs.push({ kind: "screenplay", params: { slug, chapters: String(c.number), redo: done, ...o.llm } });
      }
    }
  }
  if (o.render) {
    for (const c of rows) {
      if ((c.status !== "rendered" || o.rerender) && !chapterBusy(slug, c.number, "render")) {
        jobs.push({ kind: "render", params: { slug, chapter: c.number, ...(o.renderSeed == null ? {} : { seed: o.renderSeed }) } });
      }
    }
  }
  return jobs;
}

// The chapters of an import that nothing has been made from yet, as chapter rows: every picked chapter that is new,
// and with `force` each one on disk that is still at fetched.
function importRows(sd, items, force) {
  const numbers = [...new Set(items.map((it) => it.n))].sort((a, b) => a - b);
  const onDisk = new Map(sd.chapters.map((c) => [c.number, c]));
  return numbers.filter((n) => !onDisk.has(n) || (force && onDisk.get(n).status === "fetched"))
    .map((n) => onDisk.get(n) || { number: n, status: "fetched", will_cast: [] });
}

// The Process dialog's default jobs for the rows of an import, which are all at fetched.
async function importProcessJobs(slug, rows) {
  return processJobs(slug, rows, {
    characters: true, cast: true, looks: true, script: true, render: true,
    candidates: 3, castSeed: await nextCastSeed(slug), renderSeed: null, llm: storedLLM(),
  });
}

async function nextStep(slug, n) {
  const sd = S.data[routeKey(S.route)].serial;
  const c = sd.chapters.find((x) => x.number === n);
  const step = NEXT[c.status];
  if (!step) return;
  if (chapterBusy(slug, n)) {
    toast(`Chapter ${n} already has a job queued or running`);
    return;
  }
  if (step.kind === "render") {
    const notes = [];
    if (c.will_cast.length) notes.push(`${c.will_cast.join(", ")} ${c.will_cast.length === 1 ? "has" : "have"} no voice yet, so the narrator would read those lines.`);
    if (c.unapproved.length) notes.push(`Not approved yet: ${c.unapproved.join(", ")}.`);
    if (notes.length && !confirm(`${notes.join("\n")}\n\nRender chapter ${n} anyway?`)) return;
    await queue([{ kind: "render", params: { slug, chapter: n } }]);
  } else {
    await queue([{ kind: step.kind, params: { slug, chapters: String(n), ...storedLLM() } }]);
  }
}

// Chapter

VIEWS.chapter = (d, r) => {
  const m = d.meta;
  const slug = r.slug;
  document.title = `${m.label} · ${d.title} · Serial Audio`;
  const tabs = [
    ["script", "Script", d.script], ["text", "Text", true], ["cast", "Cast", d.script],
    ["notes", "Author notes", d.author_notes], ["details", "Details", true], ["log", "Render log", d.render_log],
  ].filter((t) => t[2]);
  const tab = tabs.find((t) => t[0] === S.chTab) ? S.chTab : tabs[0][0];
  const sc = m.script || {};
  const metaBits = [
    m.word_count && `${m.word_count.toLocaleString()} words`, sc.lines && `${sc.lines} lines`,
    sc.coverage && `coverage ${sc.coverage}`, m.published && `published ${when(m.published)}`,
  ].filter(Boolean).map(esc);
  if (m.source_url) metaBits.push(`<a href="${esc(m.source_url)}" target="_blank" rel="noopener">on the site</a>`);
  const nav = `<div class="row tight">
      ${d.prev ? `<a class="btn sm" href="#/s/${esc(slug)}/c/${d.prev}" title="Previous chapter">‹ ${d.prev}</a>` : ""}
      ${d.next ? `<a class="btn sm" href="#/s/${esc(slug)}/c/${d.next}" title="Next chapter">${d.next} ›</a>` : ""}
    </div>`;
  let body = "";
  if (tab === "script") body = scriptTab(d);
  else if (tab === "text") body = `<div class="panel pad prose">${prose(d.text)}</div>`;
  else if (tab === "cast") body = chapterCast(d, slug);
  else if (tab === "notes") body = `<div class="panel pad prose">${prose(d.author_notes)}</div><p class="muted small">Author notes are kept out of the narration.</p>`;
  else if (tab === "details") body = chapterDetails(d);
  else if (tab === "log") body = `<pre class="log">${esc(d.render_log)}</pre>`;
  return `<div class="crumbs"><a href="#/">Library</a> / <a href="#/s/${esc(slug)}">${esc(d.title)}</a></div>
    <div class="page-head">
      <div><h1>${esc(m.label)}: ${esc(m.title)}</h1>
        <div class="sub row tight"><span class="pill ${esc(m.status)}">${esc(m.status)}</span>${metaBits.join(" · ")}</div>
        <span class="live" data-live="${esc(slug)}:${m.number}"></span>
      </div>
      ${nav}
    </div>
    ${m.summary ? `<p class="summary">${esc(m.summary)}</p>` : ""}
    <div class="panel pad stack" style="margin-top:14px">
      ${chapterAudio(d, slug)}
      ${takeCheck(d)}
      <div class="row">${chapterActions(d, slug)}</div>
    </div>
    <nav class="tabs" style="margin-top:20px">${tabs.map((t) => `<button type="button" class="${t[0] === tab ? "on" : ""}" data-act="ch-tab" data-tab="${t[0]}">${t[1]}</button>`).join("")}</nav>
    ${body}`;
};

function engineLabel(engine, runner) {
  if (engine !== "breeze") return "Drama 3 in ComfyUI";
  return runner === "comfyui" ? "Breeze TTS 2 in ComfyUI" : "Breeze TTS 2 through breeze-server";
}

function chapterAudio(d, slug) {
  const m = d.meta;
  if (!d.audio) {
    const est = m.script?.lines ? ` Rendering would take about ${span(m.script.lines * (S.state?.minutes_per_line || 0.5) * 60)}.` : "";
    return `<div class="muted">No audio yet.${est}</div>`;
  }
  const r = m.render || {};
  const pos = store.get(`pos:${d.audio.url}`, 0);
  const title = `${m.label}: ${m.title}`;
  return `<div class="audio-card">
      ${playBtn(d.audio.url, title, true, true, d.title)}
      <div class="grow">
        <div><b>${clock(d.audio.seconds)}</b>${pos > 5 && pos < d.audio.seconds - 10 ? ` <span class="resume">resume at ${clock(pos)}</span>` : ""}</div>
        <div class="small muted">rendered ${esc(when(r.at))}${r.seed != null ? ` · seed ${r.seed}` : ""}${r.slots ? ` · ${plural(Object.keys(r.slots).length, "voice")}` : ""}${r.fx ? ` · effects on ${r.fx.treated_lines} lines` : ""}</div>
      </div>
      <a class="btn sm dl" href="${esc(downloadUrl(slug, m.number))}" download title="Download for offline listening">${DL_ICON}<span>Download</span></a>
    </div>`;
}

function takeCheck(d) {
  const r = d.meta.render;
  if (!r?.takes_file) return "";
  const c = r.check;
  const items = d.take_check || [];
  const listen = items.filter((t) => t.verdict === "flagged" || t.verdict === "out_of_range");
  const rest = items.filter((t) => t.verdict !== "flagged" && t.verdict !== "out_of_range");
  let head;
  if (!c) head = "The takes have not been checked against the script.";
  else if (c.skipped) head = `Take check skipped ${esc(when(c.at))}: ${esc(c.skipped)}`;
  else head = `<b>Take check.</b> ` + [`${c.checked} takes checked ${esc(when(c.at))}`, `${(c.flagged || []).length} flagged`,
    c.suspect?.length ? `${c.suspect.length} suspect` : "", c.unreadable?.length ? `${c.unreadable.length} unreadable` : "",
    c.retaken?.length ? `${c.retaken.length} taken again after a flag` : ""].filter(Boolean).join(" · ");
  const why = (t) => t.verdict === "out_of_range" ? `${clock(t.seconds || 0)} for ${t.said.split(/\s+/).length} words, kept after retakes`
    : `${t.ins} inserted, ${t.del} dropped, ${t.sub} changed`;
  const row = (t) => `<div class="stack"><div class="row tight">${t.media ? playBtn(t.media.url, `${d.meta.label}, line ${t.line + 1}`) : ""}<span class="pill ${listen.includes(t) ? "failed" : "auto"}">${esc(t.verdict.replace("_", " "))}</span><b>line ${t.line + 1}</b>${chip(t.speaker, t.name || t.speaker)}${t.direction ? `<span class="dir small">${esc(t.direction)}</span>` : ""}<span class="small muted">${why(t)}</span></div>
      <div class="small"><span class="muted">script:</span> ${esc(t.said)}</div>
      ${t.heard != null ? `<div class="small"><span class="muted">heard:</span> ${esc(t.heard || "(nothing)")}</div>` : ""}</div>`;
  return `<div class="stack">
      <div class="small${listen.length ? "" : " muted"}">${head}${listen.length ? ` · ${plural(listen.length, "take")} to listen to` : ""}</div>
      ${listen.map(row).join("")}
      ${rest.length ? `<details data-key="takes:${esc(S.route.slug)}:${d.meta.number}"><summary class="small muted">${rest.length} suspect or unreadable ${rest.length === 1 ? "take" : "takes"}, usually a name the recognizer spelled its own way</summary>${rest.map(row).join("")}</details>` : ""}
    </div>`;
}

function jobButton(label, kind, params, { confirmText = "", cls = "" } = {}) {
  return `<button class="sm ${cls}" data-act="job" data-kind="${kind}" data-params="${esc(JSON.stringify(params))}"`
    + (confirmText ? ` data-confirm="${esc(confirmText)}"` : "") + `>${label}</button>`;
}

function chapterActions(d, slug) {
  const m = d.meta;
  const n = m.number;
  const st = m.status;
  const out = [];
  const llm = storedLLM();
  if (st === "fetched") out.push(jobButton("Run character pass", "character-pass", { slug, chapters: String(n), ...llm }, { cls: "primary" }));
  else out.push(jobButton("Redo character pass", "character-pass", { slug, chapters: String(n), redo: true, ...llm },
    { confirmText: "Redo the character pass? The chapter goes back to characters and its facts are added to the bible a second time." }));
  if (st === "fetched" || st === "characters") out.push(jobButton("Write screenplay", "screenplay", { slug, chapters: String(n), ...llm }, { cls: st === "characters" ? "primary" : "" }));
  else out.push(jobButton("Redo screenplay", "screenplay", { slug, chapters: String(n), redo: true, ...llm },
    { confirmText: `Write a new screenplay for chapter ${n}? It replaces script.json${st === "rendered" ? ", and the chapter shows as scripted until it is rendered again" : ""}.` }));
  if (d.script) {
    if (st === "rendered") out.push(jobButton("Re-render", "render", { slug, chapter: n }, { confirmText: `Render chapter ${n} again? The new audio replaces the current file.` }));
    else out.push(jobButton("Render", "render", { slug, chapter: n }, { cls: st === "scripted" ? "primary" : "" }));
  }
  if (m.render?.codes_file) out.push(jobButton("Decode again", "render", { slug, chapter: n, decode_only: true }, { confirmText: "Decode the saved codes again? This replaces the audio file and takes a couple of minutes." }));
  if (m.render?.takes_file) out.push(jobButton("Join takes again", "render", { slug, chapter: n, decode_only: true }, { confirmText: "Join the saved Breeze takes again? This replaces the audio file and takes about a minute." }));
  if (m.render?.takes_file) {
    const checked = !!(m.render.check && !m.render.check.skipped);
    out.push(jobButton(checked ? "Check takes again" : "Check takes", "check-takes", { slug, chapter: n, redo: checked }));
  }
  return out.join("");
}

function scriptTab(d) {
  const names = Object.fromEntries(d.cast.map((c) => [c.id, c.name]));
  const chips = d.cast.map((c) => `<button type="button" class="chip${c.id === "narrator" ? " narrator" : ""}" style="--h:${hue(c.id)}" data-act="spk" data-id="${esc(c.id)}">${esc(c.name)} <span class="small">${c.lines}</span></button>`).join("");
  const lines = d.script.lines.map((l, i) => `<div class="line${l.speaker === "narrator" ? " narr" : ""}" data-speaker="${esc(l.speaker)}">
      <span class="idx">${i + 1}</span><span class="who">${chip(l.speaker, names[l.speaker] || l.speaker)}</span>
      <span class="txt">${l.direction ? `<span class="dir">${esc(l.direction)}</span>` : ""}${esc(l.text)}</span></div>`).join("");
  return `<div class="row tight" style="margin-bottom:12px">${chips}<button type="button" class="sm ghost" data-act="spk" data-id="">show everyone</button></div>
    <div class="panel pad script">${lines}</div>
    ${d.script.notes ? `<p class="muted small">Notes from the screenplay pass: ${esc(d.script.notes)}</p>` : ""}`;
}

function chapterCast(d, slug) {
  const rows = d.cast.map((c) => {
    let voice;
    if (c.voice) voice = `<span class="mono small">${esc(c.voice)}</span> <span class="pill ${esc(c.voice_status || "")}">${esc(c.voice_status || "?")}</span>`;
    else voice = `<span class="muted small">narrator reads</span>`;
    return `<tr><td>${chip(c.id, c.name)}</td><td class="hide-sm small muted">${esc(c.importance || "")}</td><td class="num right">${c.lines}</td><td class="num right">${c.slot ?? ""}</td><td>${voice}</td></tr>`;
  }).join("");
  return `<div class="panel table-wrap"><table class="list">
      <thead><tr><th>Speaker</th><th class="hide-sm">Importance</th><th class="right">Lines</th><th class="right">Slot</th><th>Voice</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
    ${d.plan_notes.length ? `<div class="notice" style="margin-top:12px"><ul>${d.plan_notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul></div>` : ""}
    <p class="muted small">Slots are how the render maps speakers to voices. Slot 0 is the narrator. <a href="#/s/${esc(slug)}/cast">Manage voices</a></p>`;
}

function chapterDetails(d) {
  const m = d.meta;
  const passes = Object.entries(m.passes || {}).map(([name, p]) => `<dt>${esc(name)} pass</dt><dd>${esc(p.backend)} / ${esc(p.model)}, ${esc(when(p.at))}${p.cost_estimate_usd != null ? `, about $${Number(p.cost_estimate_usd).toFixed(2)}` : ""}</dd>`).join("");
  const r = m.render;
  const made = r?.engine === "breeze" ? `Breeze TTS 2, ${esc(r.model)}, takes <span class="mono">${esc(r.takes_file)}</span>`
    : `Drama 3, codes <span class="mono">${esc(r?.codes_file)}</span>`;
  const render = r ? `<dt>Render</dt><dd>${esc(when(r.at))}, seed ${esc(r.seed)}, ${made}</dd>
      <dt>Voice slots</dt><dd>${Object.entries(r.slots || {}).map(([s, v]) => `${esc(s)}: ${esc(v)}`).join(", ")}</dd>
      ${r.notes?.length ? `<dt>Render notes</dt><dd>${r.notes.map(esc).join("<br>")}</dd>` : ""}
      ${r.effects ? `<dt>Effects</dt><dd>${Object.entries(r.effects).map(([v, e]) => `${esc(v)}: ${esc(e.effect)}`).join(", ")}${r.fx ? `, ${r.fx.raw_seconds} s raw to ${r.fx.seconds} s` : ""}</dd>` : ""}` : "";
  const present = (m.characters_present || []).map((id) => chip(id)).join(" ");
  const fresh = d.character_pass?.new?.length ? d.character_pass.new.map((c) => `${chip(c.id, c.name)} <span class="small muted">${esc(c.importance)}: ${esc(c.role)}</span>`).join("<br>") : "";
  return `<div class="panel pad"><dl class="kv">
      <dt>Chapter</dt><dd>${m.number}${m.part_title ? `, ${esc(m.part_title)}` : ""}</dd>
      <dt>Ingested</dt><dd>${esc(when(m.ingested_at))}</dd>
      ${passes}
      ${m.script ? `<dt>Script</dt><dd>${m.script.lines} lines, ${m.script.script_words} words for ${m.script.source_words} in the text (coverage ${m.script.coverage})</dd>` : ""}
      ${render}
      ${present ? `<dt>Present</dt><dd>${present}</dd>` : ""}
      ${fresh ? `<dt>New here</dt><dd>${fresh}</dd>` : ""}
      ${d.character_pass?.pronunciations?.length ? `<dt>Pronunciations</dt><dd>${d.character_pass.pronunciations.map((p) => `${esc(p.term)} (${esc(p.respelling)})`).join(", ")}</dd>` : ""}
    </dl></div>`;
}

function inline(text) {
  return esc(text).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\*(.+?)\*/g, "<i>$1</i>");
}

function prose(md) {
  return String(md || "").split(/\n{2,}/).map((block) => {
    const b = block.trim();
    if (!b) return "";
    if (/^#{1,3} /.test(b)) return `<h2>${inline(b.replace(/^#{1,3} /, ""))}</h2>`;
    if (b.startsWith(">")) return `<blockquote>${b.split("\n").map((l) => inline(l.replace(/^>\s?/, ""))).join("<br>")}</blockquote>`;
    if (b === "---") return "<hr>";
    return `<p>${b.split("\n").map(inline).join("<br>")}</p>`;
  }).join("");
}

// Cast

function castTab(sd, v, slug) {
  if (!v) return `<div class="empty">Loading…</div>`;
  const pending = v.voices.filter((x) => x.status !== "approved");
  const approved = v.voices.filter((x) => x.status === "approved");
  const usel = uselFor(slug);
  const noBio = v.voices.filter((x) => x.in_bible && !x.bio).map((x) => x.character_id || x.id);
  const bioNote = !noBio.length ? "" : `<div class="notice info">${plural(noBio.length, "voice doesn't", "voices don't")} have a casting bio yet, so ${noBio.length === 1 ? "its card shows" : "their cards show"} the bible's role and description, plot and all. ${
    activeJobs(slug, null, "bios").length ? "The bios are being written." : jobButton("Write bios", "bios", { slug, characters: noBio, ...storedLLM() })}</div>`;
  const uncastRows = v.uncast.map((u) => `<tr class="${usel.has(u.id) ? "sel" : ""}">
      <td><input type="checkbox" data-change="usel" data-id="${esc(u.id)}" ${usel.has(u.id) ? "checked" : ""} aria-label="Select ${esc(u.name)}"></td>
      <td><b>${esc(u.name)}</b> <span class="mono small muted">${esc(u.id)}</span>${u.bio || u.role ? `<div class="small muted">${esc(u.bio || u.role)}</div>` : ""}</td>
      <td><span class="tag">${esc(u.importance)}</span>${u.speaks ? "" : ` <span class="tag">silent so far</span>`}${u.policy ? ` <span class="pill auto">will be cast</span>` : ""}</td>
      <td class="num right hide-sm">${u.chapters}</td>
      <td class="small muted hide-sm">${u.brief ? esc(u.brief.instruct) : "no brief yet"}</td>
    </tr>`).join("");
  return `
    ${pending.length ? `<div class="notice info">${plural(pending.length, "voice is", "voices are")} waiting for you to listen. Approve the take you like, file another candidate, or recast with a new description.</div>` : ""}
    ${v.narrator_open ? `<div class="notice info">This serial has no narrator voice yet. ${v.needs_narrator ? "A cast for everyone designs one, or you can" : "Before its first cast you can"} <button class="sm" data-act="copy-voice-open" data-id="narrator">copy a voice…</button></div>` : ""}
    ${bioNote}
    ${pending.length ? `<div class="section-head"><h2>To review</h2></div><div class="voices">${pending.map((x) => voiceCard(x, slug)).join("")}</div>` : ""}
    <div class="section-head"><h2>Approved</h2><span class="muted small">${approved.length ? "" : "none yet"}</span></div>
    ${approved.length ? `<div class="panel">${approved.map((x) => voiceRow(x, slug)).join("")}</div>` : ""}
    <div class="section-head"><h2>No voice yet</h2>
      <div class="row tight">
        <button class="sm" data-act="copy-voice-open" ${usel.size === 1 ? "" : "disabled"} title="Select one character, and give it a voice that another serial has">Copy a voice to the selected…</button>
        <button class="sm" data-act="cast-open" data-mode="sel" ${usel.size ? "" : "disabled"}>Cast selected…</button>
        <button class="sm primary" data-act="cast-open" data-mode="all">Cast everyone who needs a voice…</button>
      </div></div>
    <div class="panel table-wrap"><table class="list">
      <thead><tr><th></th><th>Character</th><th>Importance</th><th class="hide-sm right">Chapters</th><th class="hide-sm">Cached brief</th></tr></thead>
      <tbody>${uncastRows || `<tr><td colspan="5" class="empty">Everyone in the bible has a voice.</td></tr>`}</tbody>
    </table></div>
    <p class="muted small">Casting everyone covers major and recurring characters who have spoken. The narrator reads the lines of anyone without a voice. The next free seed range starts at ${v.next_seed}.</p>`;
}

// An approved voice as one row that opens to its card.
function voiceRow(x, slug) {
  return `<details class="char" data-key="voice:${esc(x.id)}">
      <summary>${x.media ? playBtn(x.media.url, `${x.name}, filed voice`) : ""}<span class="name">${esc(x.name)}</span>
        ${x.importance ? `<span class="tag">${esc(x.importance)}</span>` : ""}
        <span class="small muted">${x.chapters ? `in ${plural(x.chapters, "chapter")}` : ""}</span>
        <span class="grow"></span>
        ${(x.findings || []).length ? `<span class="pill review">takes flagged</span>` : ""}
      </summary>
      ${lazyBody(`voice:${x.id}`, () => voiceCard(x, slug), "body voice-body")}</details>`;
}

function voiceCard(x, slug) {
  const chosen = x.candidates[x.chosen] || {};
  const facts = [
    x.importance && `<span class="tag">${esc(x.importance)}</span>`,
    `seed ${esc(x.seed)}`,
    chosen.score != null && `match ${Number(chosen.score).toFixed(2)}`,
    x.chapters && `in ${plural(x.chapters, "chapter")}`,
    x.rendered_in.length && `rendered in ${esc(rangeText(x.rendered_in))}`,
    x.copied_from && `copied from ${esc(x.copied_from.id)} of ${esc(titled(x.copied_from.slug))}`,
    x.effect && `<span class="tag">${esc(x.effect.effect)} effect</span>`,
  ].filter(Boolean).join(" · ");
  const bio = x.bio || [x.role, x.description].filter(Boolean).join(" ");
  const rounds = () => x.history.slice().reverse().map((h) => `<div class="round">
      <div class="small muted">Earlier round${h.replaced_at ? `, replaced ${esc(when(h.replaced_at))}` : ""}${h.why_replaced ? `: ${esc(h.why_replaced)}` : ""}</div>
      <div class="instruct small">${esc(h.instruct)}</div>
      ${candidates(x, h.candidates, null, h.replaced_at)}</div>`).join("");
  const count = x.candidates.length + x.history.reduce((t, h) => t + (h.candidates || []).length, 0);
  return `<div class="panel voice${x.status !== "approved" ? " pending" : ""}">
      <div class="who">${x.media ? playBtn(x.media.url, `${x.name}, filed voice`) : ""}
        <div class="grow"><h3>${esc(x.name)}</h3><div class="mono small muted">${esc(x.id)}</div></div>
        <span class="pill ${esc(x.status)}">${esc(x.status)}</span></div>
      <div class="small muted">${facts}</div>
      ${(x.findings || []).length ? `<div class="notice warn small">The take check flags many of this voice's takes for one reason, so the cause may be the voice, and those takes are not taken again: ${x.findings.map((f) => `chapter ${esc(f.chapter)} (${esc(f.reason)}, ${esc(f.takes)} of ${esc(f.of)} takes)`).join(", ")}.</div>` : ""}
      ${x.bio ? `<div class="bio open">${esc(bio)}</div>` : bio ? `<div class="bio${OPEN.has(`bio:${x.id}`) ? " open" : ""}" data-act="expand" data-key="bio:${esc(x.id)}" title="Click to expand">${esc(bio)}</div>` : ""}
      <div class="instruct${OPEN.has(`instruct:${x.id}`) ? " open" : ""}" data-act="expand" data-key="instruct:${esc(x.id)}" title="Click to expand">${esc(x.instruct)}</div>
      <div class="sample">“${esc(x.sample_text)}”</div>
      <details class="cands" data-key="cands:${esc(x.id)}"><summary>${plural(count, "candidate")}${x.history.length ? ` across ${x.history.length + 1} rounds` : ""}</summary>
        ${lazyBody(`cands:${x.id}`, () => candidates(x, x.candidates, x.seed) + rounds(), "")}
      </details>
      <div class="actions">
        ${x.status !== "approved" ? `<button class="sm primary" data-act="pick" data-id="${esc(x.id)}" data-seed="${esc(x.seed)}" data-approve="1">Approve</button>` : ""}
        <button class="sm" data-act="recast" data-id="${esc(x.id)}">Recast…</button>
        <button class="sm" data-act="copy-voice-open" data-id="${esc(x.id)}">Copy a voice…</button>
        ${x.bio ? jobButton("Rewrite bio", "bios", { slug, characters: [x.id], redo: true, ...storedLLM() }) : ""}
      </div>
    </div>`;
}

// The candidates of one round of a voice. An earlier round has the time it was replaced, which names it in a pick,
// because two rounds can have a candidate of one seed.
function candidates(x, list, current, round) {
  const from = round ? ` data-round="${esc(round)}"` : "";
  return (list || []).map((c) => {
    const isCurrent = c.seed === current;
    const btns = [];
    if (!isCurrent) btns.push(`<button class="sm" data-act="pick" data-id="${esc(x.id)}" data-seed="${c.seed}"${from} title="File this take and keep the status">File</button>`);
    if (!isCurrent || x.status !== "approved") btns.push(`<button class="sm" data-act="pick" data-id="${esc(x.id)}" data-seed="${c.seed}"${from} data-approve="1">${isCurrent ? "Approve" : "File and approve"}</button>`);
    return `<div class="cand${isCurrent ? " chosen" : ""}">
      ${c.media ? playBtn(c.media.url, `${x.name}, seed ${c.seed}`) : `<span class="small muted">no clip</span>`}
      <div><div>seed ${esc(c.seed)}${c.score != null ? ` · match ${Number(c.score).toFixed(2)}` : ""}${c.clipped ? " · clipped" : ""}${isCurrent ? " · filed" : ""}</div>
        ${c.score != null && Number(c.score) < 0.999 ? `<div class="tr">heard: ${esc(c.transcript)}</div>` : ""}</div>
      <div class="btns">${btns.join("")}</div></div>`;
  }).join("");
}

function openRecast(slug, x, nextSeed) {
  openDialog({
    title: `Recast ${x.name}`,
    body: `<p class="small muted">Designs new candidates and files the best transcript match. The current voice moves to an earlier round, where you can still pick it.</p>
      <label class="field"><span>Voice description</span><textarea name="instruct">${esc(x.instruct)}</textarea></label>
      <label class="inline small"><input type="checkbox" name="redo_brief"> ask the casting pass for a fresh description instead</label>
      <div class="fields">
        <label class="field"><span>Candidates</span><input type="number" name="candidates" value="4" min="1" max="12"></label>
        <label class="field"><span>First seed</span><input type="number" name="seed" value="${nextSeed}" min="0"></label>
      </div>
      <label class="field"><span>Why replace it (kept with the old voice)</span><input type="text" name="note" placeholder="too young, too nasal, ..."></label>
      ${llmFields()}`,
    submit: "Queue recast",
    onInput: (form) => {
      field(form, "instruct").disabled = checked(form, "redo_brief");
      $("#dlg-note").textContent = `Makes ${field(form, "candidates").value} candidates from seed ${field(form, "seed").value}.`;
    },
    onSubmit: async (form) => {
      const redo = checked(form, "redo_brief");
      const instruct = field(form, "instruct").value.trim();
      if (!redo && !instruct) throw new Error("Write a voice description or ask for a fresh one");
      await queue([{ kind: "cast", params: {
        slug, characters: [x.id], recast: true, candidates: num(form, "candidates"), seed: num(form, "seed"),
        note: field(form, "note").value.trim() || undefined, instruct: redo ? undefined : instruct, redo_brief: redo,
        ...llmParams(form, true),
      } }]);
    },
  });
}

function openCast(slug, ids, v) {
  const one = ids.length === 1 ? v.uncast.find((u) => u.id === ids[0]) : null;
  const who = ids.length ? ids.map((id) => esc(v.uncast.find((u) => u.id === id)?.name || id)).join(", ") : "every major or recurring character who has spoken and has no voice";
  openDialog({
    title: ids.length ? `Cast ${plural(ids.length, "character")}` : "Cast everyone who needs a voice",
    body: `<p class="small">${who}</p>
      <p class="small muted">A casting pass writes a voice description and a sample line. Breeze then designs the candidates, unless the serial names another engine, and each is transcribed and the best match filed with status auto.</p>
      ${one ? `<label class="field"><span>Voice description (leave empty to let the casting pass write it)</span><textarea name="instruct">${esc(one.brief?.instruct || "")}</textarea></label>` : ""}
      <div class="fields">
        <label class="field"><span>Candidates</span><input type="number" name="candidates" value="3" min="1" max="12"></label>
        <label class="field"><span>First seed</span><input type="number" name="seed" value="${v.next_seed}" min="0"></label>
      </div>
      <label class="inline small"><input type="checkbox" name="dry_run"> write the briefs only, make no audio</label>
      <label class="inline small"><input type="checkbox" name="redo_brief"> ignore cached briefs and ask the casting pass again</label>
      ${llmFields()}`,
    submit: "Queue",
    onSubmit: async (form) => {
      const params = { slug, characters: ids, candidates: num(form, "candidates"), seed: num(form, "seed"),
        dry_run: checked(form, "dry_run"), redo_brief: checked(form, "redo_brief"), ...llmParams(form, true) };
      if (one) {
        const text = field(form, "instruct").value.trim();
        if (text && text !== (one.brief?.instruct || "").trim()) params.instruct = text;
      }
      await queue([{ kind: "cast", params }]);
      uselFor(slug).clear();
    },
  });
}

// Gives one id of a serial, the narrator or a character, a voice that another serial has, or another voice of
// this one. The dialog lists the voices of the serial that is picked, and plays the one that is picked.
async function openCopyVoice(slug, id, v) {
  const x = v.voices.find((y) => y.id === id);
  const name = x?.name || (id === "narrator" ? "Narrator" : v.uncast.find((u) => u.id === id)?.name || id);
  const { serials } = S.data.library && !S.stale.has("library") ? S.data.library : await get("/api/serials");
  const kept = store.get("voiceFrom", "");
  const first = (serials.find((s) => s.slug === kept) || serials.find((s) => s.slug !== slug) || serials[0]).slug;
  const token = String(Date.now());
  const found = {};
  let listed = null;
  const picked = (form) => (found[field(form, "from").value] || []).find((y) => y.id === field(form, "voice").value);
  const fill = async (form) => {
    const from = field(form, "from").value;
    if (!found[from]) {
      $("#dlg-submit").disabled = true;
      const got = (await voicesFor(from)).voices.filter((y) => from !== slug || y.id !== id);
      found[from] = got;
    }
    // The answer can come after another serial was picked, or after the dialog was closed.
    if (field(form, "token")?.value !== token || field(form, "from").value !== from) return;
    if (listed !== from) {
      const same = found[from].some((y) => y.id === id) ? id : found[from][0]?.id;
      field(form, "voice").innerHTML = options(found[from].map((y) => [y.id, `${y.name} · ${y.status}`]), same);
      listed = from;
    }
    const y = picked(form);
    $("#copy-preview").innerHTML = !y ? `<span class="small muted">This serial has no voice to copy.</span>`
      : `<div class="who">${y.media ? playBtn(y.media.url, `${y.name}, filed voice`) : ""}
          <div class="grow"><b>${esc(y.name)}</b><div class="small muted">seed ${esc(y.seed)}${y.rendered_in.length ? ` · rendered in ${esc(rangeText(y.rendered_in))}` : ""}</div></div>
          <span class="pill ${esc(y.status)}">${esc(y.status)}</span></div>
        <div class="instruct open">${esc(y.instruct)}</div>`;
    $("#dlg-submit").disabled = !y;
  };
  openDialog({
    title: `Copy a voice to ${name}`,
    body: `<p class="small muted">Gives ${esc(name)} a voice that another serial has, or another voice of this one. It is a copy, so a later recast there doesn't change it here.${x ? " The current voice moves to an earlier round, where you can still pick it." : ""}</p>
      <input type="hidden" name="token" value="${token}">
      <label class="field"><span>Serial</span><select name="from">${options(serials.map((s) => [s.slug, s.title]), first)}</select></label>
      <label class="field"><span>Voice</span><select name="voice"></select></label>
      <div class="panel voice" id="copy-preview"><span class="small muted">Loading…</span></div>
      ${id === "narrator" && !x && !v.needs_narrator ? `<p class="small muted">No character pass has read this serial yet, so nobody knows who narrates it. If a named character turns out to narrate it, copy this voice to that character too, or the narration and the character's own lines are in two voices.</p>` : ""}
      ${x ? `<label class="field"><span>Why replace it (kept with the old voice)</span><input type="text" name="note" placeholder="too young, too nasal, ..."></label>` : ""}
      ${x?.rendered_in.length ? `<p class="small muted">The current voice has lines in ${x.rendered_in.length > 1 ? "chapters" : "chapter"} ${esc(rangeText(x.rendered_in))}. The next render of a chapter makes those lines again.</p>` : ""}`,
    submit: "Queue",
    onInput: (form) => { fill(form).catch((e) => toast(e.message, true)); },
    onSubmit: async (form) => {
      const from = field(form, "from").value;
      const y = listed === from ? picked(form) : null;
      if (!y) throw new Error("Pick a voice to copy.");
      store.set("voiceFrom", from);
      await queue([{ kind: "copy-voice", params: { slug, character: id, from, voice: y.id, seed: y.seed ?? undefined,
        note: field(form, "note")?.value.trim() || undefined } }]);
      uselFor(slug).delete(id);
    },
  });
}

// Looks and images

// The library's styles that a serial has an image in.
function drawnStyles(b) {
  return b.draw.styles.filter((s) => s.drawn);
}

// The image style the Bible tab shows for a serial: the one last chosen there when the serial has an image in it,
// else the first one it has an image in, else the library's first.
function shownStyle(b, slug) {
  const drawn = drawnStyles(b).map((s) => s.name);
  const chosen = store.get(`style:${slug}`, null);
  return drawn.includes(chosen) ? chosen : drawn[0] || b.draw.styles[0]?.name || null;
}

// Whether a queued or running draw in the style takes the subject, named or as one of everyone.
function drawBusy(slug, key, style) {
  const [kind, id] = key.split("/");
  return activeJobs(slug, null, "draw").some((j) => {
    if (j.meta?.style && style && j.meta.style !== style) return false;
    const named = (j.meta?.characters || []).length + (j.meta?.settings || []).length;
    return !named || (j.meta?.[kind] || []).includes(id);
  });
}

function passage(quote) {
  return `<q class="passage">${esc(quote).replace(/\*+([^*]+)\*+/g, "<em>$1</em>").replaceAll("*", "")}</q>`;
}

function lookList(look) {
  if (!look?.length) return "";
  return `<div><b>Looks</b><ul class="facts">${look.map((f) => `<li><b>ch ${esc(f.chapter)}</b><span>${esc(f.text)}${
    f.lasting === false ? ` <span class="tag">that scene</span>` : ""}${f.quote ? passage(f.quote) : ""}</span></li>`).join("")}</ul></div>`;
}

function paintedFrom(key, details) {
  const quoted = (details || []).filter((f) => f.quote);
  if (!quoted.length) return "";
  return `<details class="cands" data-key="from:${esc(key)}"><summary>Painted from ${plural(quoted.length, "passage")}</summary>
      <ul class="facts">${quoted.map((f) => `<li><b>ch ${esc(f.chapter)}</b>${passage(f.quote)}</li>`).join("")}</ul></details>`;
}

function titled(slug) {
  const words = String(slug || "").replaceAll("-", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function thumb(image) {
  return image?.thumb ? `<img class="thumb" src="${esc(image.thumb)}" alt="" loading="lazy">` : `<span class="thumb none"></span>`;
}

function picks(key, image, list, current) {
  return `<div class="picks">${(list || []).filter((c) => c.thumb).map((c) => {
    const filed = c.seed === current;
    const btn = !filed ? `<button class="sm" data-act="pick-image" data-key="${esc(key)}" data-seed="${esc(c.seed)}">Use this</button>`
      : image.status !== "approved" ? `<button class="sm primary" data-act="pick-image" data-key="${esc(key)}" data-seed="${esc(c.seed)}">Approve</button>`
        : `<span class="small muted">filed</span>`;
    return `<figure class="${filed ? "chosen" : ""}"><a href="${esc(c.url)}" target="_blank" rel="noopener" data-act="zoom" data-caption="Seed ${esc(c.seed)}"><img src="${esc(c.thumb)}" alt="Candidate, seed ${esc(c.seed)}" loading="lazy"></a><figcaption>${btn}</figcaption></figure>`;
  }).join("")}</div>`;
}

function imageBlock(slug, key, name, image, look, models, style) {
  const drawBtn = drawBusy(slug, key, style) ? `<span class="small muted">a draw is queued</span>`
    : `<button class="sm" data-act="draw-open" data-key="${esc(key)}">${image ? "Redraw…" : "Draw…"}</button>`;
  if (!image) {
    return `<div class="row tight"><span class="small muted">No image yet${look?.length || key.startsWith("characters/") ? "" : ", and the text has not said what to draw"}.</span>${drawBtn}</div>`;
  }
  const rounds = image.history.slice().reverse().map((h) => `<div class="round">
      <div class="small muted">Earlier round${h.replaced_at ? `, replaced ${esc(when(h.replaced_at))}` : ""}${h.why_replaced ? `: ${esc(h.why_replaced)}` : ""}</div>
      ${picks(key, image, h.candidates, null)}</div>`).join("");
  return `<div class="art">
      ${image.url ? `<a href="${esc(image.url)}" target="_blank" rel="noopener" data-act="zoom" data-caption="${esc(name)}"><img class="main" src="${esc(image.url)}" alt="${esc(name)}" loading="lazy"></a>` : ""}
      <div class="stack">
        <div class="row tight"><span class="pill ${esc(image.status)}">${esc(image.status)}</span>
          <span class="small muted">seed ${esc(image.seed)} · ${esc(models[image.model] || image.model)}</span>${drawBtn}</div>
        ${image.new_facts ? `<div class="notice info small">The text has given ${plural(image.new_facts, "more detail")} since this image was described. Redraw to use ${image.new_facts === 1 ? "it" : "them"}.</div>`
    : image.changed ? `<div class="notice info small">The text's details are not the ones this image was described from. Redraw to use them.</div>` : ""}
        <div class="small muted">${esc(image.brief)}</div>
        ${paintedFrom(key, image.details)}
        ${picks(key, image, image.candidates, image.seed)}
        ${rounds ? `<details class="cands" data-key="art:${esc(key)}"><summary>${plural(image.history.length, "earlier round")}</summary>${rounds}</details>` : ""}
      </div></div>`;
}

function looksBar(b, slug) {
  const { read, unread } = b.looks;
  const total = read.length + unread.length;
  const d = b.draw;
  const reading = activeJobs(slug, null, "look-pass").length > 0;
  const looks = !total ? "No chapter has a character pass yet, so no chapter can be read for looks."
    : `Read from ${read.length} of ${plural(total, "chapter")} for what people and places look like.`
      + (!unread.length ? "" : reading ? " A look pass is queued." : ` ${jobButton(`Read ch ${esc(rangeText(unread))}`, "look-pass",
        { slug, chapters: rangeText(unread).replaceAll(" ", ""), ...storedLLM(), model: undefined }, { cls: "primary" })}`);
  const style = shownStyle(b, slug);
  const st = d.styles.find((s) => s.name === style);
  const drawn = drawnStyles(b);
  const ready = st ? st.ready : d.ready;
  const inStyle = drawn.length > 1 ? ` in the ${titled(style).toLowerCase()} style` : "";
  const images = (ready ? `${plural(ready, "main character or common setting has", "main characters and common settings have")} no image${inStyle}.`
    : `Every main character and common setting has an image${inStyle}.`)
    + (d.undescribed ? ` ${plural(d.undescribed, "setting waits", "settings wait")} for a look detail from the text.` : "")
    + (!ready ? "" : activeJobs(slug, null, "draw").length ? " A draw is queued." : ` <button class="sm primary" data-act="draw-open" data-key="">Draw them…</button>`);
  const pick = drawn.length < 2 ? "" : `<div class="row tight"><b>Style.</b>
      <div class="filters">${drawn.map((s) => `<button class="${s.name === style ? "on" : ""}" data-act="bible-style" data-style="${esc(s.name)}">${esc(titled(s.name))}</button>`).join("")}</div></div>`;
  return `<div class="panel pad stack" style="margin-bottom:12px">
      <div><b>Looks.</b> ${looks}</div>
      <div><b>Images.</b> ${images}</div>
      ${pick}
      ${st?.drawn && st.text ? `<div class="small muted">${drawn.length > 1 ? (st.own ? "This serial's own text: " : "") : `${esc(titled(style))} style${st.own ? ", this serial's own text" : ""}: `}${esc(st.text)}</div>` : ""}
    </div>`;
}

function openDraw(slug, key, b) {
  const [kind, id] = key ? key.split("/") : [];
  const subject = !key ? null : kind === "settings" ? b.settings.find((s) => s.id === id)
    : b.characters.find((c) => c.id === id) || b.characters.flatMap((c) => c.appearances || []).find((a) => a.id === id);
  const style = shownStyle(b, slug);
  const image = subject?.images?.[style];
  const d = b.draw;
  const entry = (name) => d.styles.find((s) => s.name === name);
  // The text the serial paints with in a style, the library's text of it, and whether the first is the serial's own.
  const textOf = (name) => entry(name)?.text || "";
  const sharedOf = (name) => (entry(name)?.own ? entry(name).shared : entry(name)?.text) || "";
  const ownOf = (name) => !!entry(name)?.own;
  const common = `<div class="fields">
      <label class="field"><span>Candidates</span><input type="number" name="candidates" value="2" min="1" max="8"></label>
      <label class="field"><span>Image model</span><select name="image_model">${options(Object.entries(d.models), d.model)}</select></label>
    </div>
    <div class="fields">
      <label class="field"><span>Style</span><select name="style">${options([...d.styles.map((s) => [s.name, titled(s.name)]), ["", "A new style…"]], style || "")}</select></label>
      <label class="field"><span>Name of the new style</span><input type="text" name="style_new" placeholder="film, anime, ink wash ..."${style ? " disabled" : ""}></label>
    </div>
    <label class="field"><span>Text of the style (a change applies from this draw on)</span><textarea name="style_text" rows="3" placeholder="Leave it empty, and the style pass writes one from the style's name">${esc(textOf(style))}</textarea></label>
    <label class="inline small"><input type="checkbox" name="style_own"${ownOf(style) ? " checked" : ""}> this text is for this serial alone, and the other serials keep the library's text</label>`;
  let last = style || "";
  let lastOwn = ownOf(last);
  const styleInput = (form) => {
    const picked = field(form, "style").value;
    const own = field(form, "style_own");
    const text = field(form, "style_text");
    field(form, "style_new").disabled = !!picked;
    if (picked !== last) {
      text.value = textOf(picked);
      own.checked = ownOf(picked);
    } else if (own.checked !== lastOwn && text.value.trim() === (lastOwn ? textOf(picked) : sharedOf(picked))) {
      // The box changed over a text that was not edited, so the field shows the other of the two texts.
      text.value = own.checked ? textOf(picked) : sharedOf(picked);
    }
    // A serial's own text stands in for a text the library has.
    own.disabled = !sharedOf(picked) && !ownOf(picked);
    if (own.disabled) own.checked = false;
    last = picked;
    lastOwn = own.checked;
  };
  const styleOf = (form) => {
    const name = field(form, "style").value
      || field(form, "style_new").value.trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
    const text = field(form, "style_text").value.trim();
    if (!name && d.styles.length) throw new Error("Name the new style, or pick one of the library's styles.");
    const own = checked(form, "style_own");
    if (own && !text) throw new Error("Write this serial's own text of the style, or clear the box under it.");
    if (name) store.set(`style:${slug}`, name);
    if (own) {
      const same = ownOf(name) && text === textOf(name);
      return { style: name || undefined, style_text: same ? undefined : text, style_own: same ? undefined : true };
    }
    // Without the box the text is the library's, and a serial that had its own paints with the library's again.
    return { style: name || undefined, style_text: text && text !== sharedOf(name) ? text : undefined, style_shared: ownOf(name) || undefined };
  };
  if (!subject) {
    openDialog({
      title: "Draw everyone who needs an image",
      body: `<p class="small">Every major or recurring character, each second appearance of one that two chapters show, and every setting with scenes in two chapters that a look pass has described, that has no image in the style. A draw takes 24 at most, the most important first. Any other appearance has its own Draw button.</p>
        <p class="small muted">An image pass writes a description of each from its bible entry and its look details, and ComfyUI on the laptop paints the candidates. The first is filed, and you pick another on this page.</p>
        ${common}
        <label class="inline small"><input type="checkbox" name="backlog" checked> background work: it starts when the queue is empty and gives the laptop to any other job</label>
        ${llmFields()}`,
      submit: "Queue",
      onInput: styleInput,
      onSubmit: async (form) => {
        await queue([{ kind: "draw", params: { slug, candidates: num(form, "candidates"), image_model: field(form, "image_model").value, ...styleOf(form), ...llmParams(form, true),
          backlog: checked(form, "backlog") || undefined } }]);
      },
    });
    return;
  }
  openDialog({
    title: `${image ? "Redraw" : "Draw"} ${subject.name}`,
    body: `<p class="small muted">${image ? "Paints new candidates and files the first. The image it has moves to an earlier round, where you can still pick it."
      : "An image pass writes the description from the bible entry and the look details, unless you write one here."}</p>
      <label class="field"><span>Description (the style and the framing are added to it)</span><textarea name="prompt" rows="6">${esc(image?.brief || "")}</textarea></label>
      <label class="inline small"><input type="checkbox" name="redo_brief"> ask the image pass for a fresh description instead</label>
      ${common}
      ${image ? `<label class="field"><span>Why replace it (kept with the old image)</span><input type="text" name="note" placeholder="too old, wrong hair, ..."></label>` : ""}
      ${llmFields()}`,
    submit: "Queue",
    onInput: (form) => { field(form, "prompt").disabled = checked(form, "redo_brief"); styleInput(form); },
    onSubmit: async (form) => {
      const redo = checked(form, "redo_brief");
      const text = field(form, "prompt").value.trim();
      const st = styleOf(form);
      const has = !!subject.images?.[st.style || d.styles[0]?.name];
      await queue([{ kind: "draw", params: {
        slug, [kind]: [id], redraw: has, candidates: num(form, "candidates"), image_model: field(form, "image_model").value,
        ...st,
        prompt: !redo && text && text !== (image?.brief || "").trim() ? text : undefined, redo_brief: redo,
        note: (has && image && field(form, "note").value.trim()) || undefined, ...llmParams(form, true),
      } }]);
    },
  });
}

// The images of one subject, shown large one at a time
const ZOOM = { list: [], at: 0 };

function showZoom() {
  const it = ZOOM.list[ZOOM.at];
  $("#zoom-img").src = it.url;
  $("#zoom-open").href = it.url;
  $("#zoom-cap").textContent = `${it.caption}${ZOOM.list.length > 1 ? ` · ${ZOOM.at + 1} of ${ZOOM.list.length}` : ""}`;
  $$("[data-act=zoom-step]").forEach((b) => { b.hidden = ZOOM.list.length < 2; });
}

function zoomStep(by) {
  if (ZOOM.list.length < 2) return;
  ZOOM.at = (ZOOM.at + by + ZOOM.list.length) % ZOOM.list.length;
  showZoom();
}

// Bible

function bibleTab(b) {
  if (!b) return `<div class="empty">Loading…</div>`;
  const slug = S.route.slug;
  const imps = ["all", ...IMPORTANCE];
  const style = shownStyle(b, slug);
  const art = (x) => x.images?.[style] || null;
  // what the image filter reads of a row: the state of its image in the style, and whether the text has moved on
  const artOf = (x) => ` data-art="${art(x) ? esc(art(x).status) : "none"}"${art(x) && (art(x).new_facts || art(x).changed) ? " data-fresh" : ""}`;
  const chars = b.characters.map((c) => {
    const ch = c.chapters_present || [];
    const search = [c.id, c.name, ...(c.aliases || []), c.role].join(" ").toLowerCase();
    const body = () => {
      const facts = (c.facts || []).map((f) => `<li><b>ch ${esc(f.chapter)}</b><span>${esc(f.text)}</span></li>`).join("");
      return `${imageBlock(slug, `characters/${c.id}`, c.name, art(c), c.look, b.draw.models, style)}
        ${lookList(c.look)}
        ${(c.appearances || []).map((a) => `<div class="appearance"><div><b>${esc(titled(a.appearance))}.</b> <span class="small muted">A second appearance, with an image of its own.</span></div>
          ${imageBlock(slug, `characters/${a.id}`, a.name, art(a), a.look, b.draw.models, style)}
          ${lookList(a.look)}</div>`).join("")}
        <div><span class="mono small muted">${esc(c.id)}</span>${c.aliases?.length ? ` · also ${esc(c.aliases.join(", "))}` : ""}</div>
        ${ch.length > 3 ? `<div><b>Chapters.</b> ${esc(rangeText(ch))}</div>` : ""}
        ${c.bio ? `<div><b>Casting bio.</b> ${esc(c.bio)}</div>` : ""}
        <div><b>Role.</b> ${esc(c.role)}</div>
        ${c.description ? `<div><b>Description.</b> ${esc(c.description)}</div>` : ""}
        <div><b>Voice brief.</b> ${esc(c.voice_brief)}</div>
        ${facts ? `<div><b>Facts</b><ul class="facts">${facts}</ul></div>` : ""}`;
    };
    return `<details class="char" data-key="char:${esc(c.id)}" data-search="${esc(search)}" data-imp="${esc(c.importance)}"${artOf(c)}>
      <summary>${thumb(art(c))}<span class="name">${esc(c.name)}</span><span class="tag">${esc(c.importance)}</span>
        <span class="small muted">${esc(c.gender)}, ${esc(String(c.age_group || "").replace("_", " "))}</span>
        <span class="small muted">${esc(chapterSpan(ch))}</span>
        <span class="grow"></span>
        ${c.voice_id ? `<span class="pill ${esc(c.voice_status || "")}">voice ${esc(c.voice_status || "filed")}</span>` : c.speaks === false ? `<span class="tag">silent</span>` : `<span class="small muted">no voice</span>`}
      </summary>
      ${lazyBody(`char:${c.id}`, body)}</details>`;
  }).join("");
  const places = b.settings.map((s) => {
    const ch = s.chapters_present || [];
    const search = [s.id, s.name, ...(s.aliases || []), s.description].join(" ").toLowerCase();
    const body = () => `${s.description ? `<div>${esc(s.description)}</div>` : ""}
        ${imageBlock(slug, `settings/${s.id}`, s.name, art(s), s.look, b.draw.models, style)}
        ${lookList(s.look)}
        ${ch.length > 3 ? `<div><b>Chapters.</b> ${esc(rangeText(ch))}</div>` : ""}
        <div><span class="mono small muted">${esc(s.id)}</span>${s.aliases?.length ? ` · also ${esc(s.aliases.join(", "))}` : ""}</div>`;
    return `<details class="char" data-key="place:${esc(s.id)}" data-search="${esc(search)}"${artOf(s)}>
      <summary>${thumb(art(s))}<span class="name">${esc(s.name)}</span>
        <span class="small muted">${esc(chapterSpan(ch))}</span>
        <span class="grow"></span>
        ${art(s) ? `<span class="pill ${esc(art(s).status)}">image ${esc(art(s).status)}</span>` : `<span class="small muted">no image</span>`}
      </summary>
      ${lazyBody(`place:${s.id}`, body)}</details>`;
  }).join("");
  const arts = [["all", "all"], ["none", "no image"], ["review", "not approved"], ["fresh", "new details"]];
  const prons = [...b.pronunciations].sort((x, y) => (y.say ? 1 : 0) - (x.say ? 1 : 0));
  const overrides = prons.filter((p) => p.say).length;
  const busy = new Set((S.state?.jobs || []).filter((j) => j.kind === "say-as" && j.slug === S.route.slug
    && (j.status === "queued" || j.status === "running")).map((j) => j.meta?.term));
  const pronRow = (p) => S.pronEdit === p.term ? pronEditRow(p) : `<tr class="${p.say ? "override" : ""}">
      <td><b>${esc(p.term)}</b></td>
      <td class="mono hide-sm">${esc(p.respelling || "")}</td>
      <td>${p.say ? `<b>${esc(p.say)}</b>` : `<span class="small muted">as written</span>`}</td>
      <td class="small muted hide-sm">${esc(p.note || "")}</td>
      <td class="num right hide-sm">${esc(p.chapter ?? "")}</td>
      <td class="right">${busy.has(p.term) ? `<span class="small muted nowrap">saving…</span>`
        : `<button class="sm ghost" data-act="pron-edit" data-term="${esc(p.term)}">${p.say ? "Edit" : "Override"}</button>`}</td></tr>`;
  const pron = (S.pronEdit === "" ? pronEditRow({ term: "" }) : "") + prons.map(pronRow).join("");
  return `${looksBar(b, slug)}<div class="row" style="margin-bottom:12px">
      <input type="search" id="bible-q" data-input="bible-q" placeholder="Search names, aliases, roles, places" value="${esc(S.bibleQ)}" class="grow" style="min-width:200px">
      <label class="inline small" title="A row's facts, looks and descriptions are built when it opens, so the browser's own search doesn't find them"><input type="checkbox" id="bible-text" data-change="bible-text"${S.bibleText ? " checked" : ""}> in facts and looks too</label>
    </div>
    <div class="row" style="margin-bottom:12px">
      <div class="filters">${imps.map((i) => `<button class="${S.bibleImp === i ? "on" : ""}" data-act="bible-imp" data-imp="${i}">${i.replace("_", " ")}</button>`).join("")}</div>
      <div class="filters"><span class="small muted">Image</span>${arts.map(([v, label]) => `<button class="${S.bibleArt === v ? "on" : ""}" data-act="bible-art" data-art="${v}">${label}</button>`).join("")}</div>
    </div>
    <div class="panel">${chars || `<div class="empty">The bible is empty. Run the character pass.</div>`}</div>
    <div class="section-head"><h2>Settings</h2><span class="muted small grow">${b.settings.length || ""}</span></div>
    <p class="small muted">The places where scenes happen, from the look pass. A setting with scenes in two chapters or more gets an image.</p>
    <div class="panel">${places || `<div class="empty">None yet. The look pass adds them.</div>`}</div>
    <div class="section-head"><h2>Pronunciations</h2><span class="muted small grow">${prons.length}${overrides ? ` · ${plural(overrides, "override")}` : ""}</span>
      <button class="sm" data-act="pron-edit" data-term="">Add an override</button></div>
    ${how("pron", "An override replaces the term with its spoken form in every line a voice reads, as a whole word with the same capitals. The text and the script keep the original spelling. A change applies from the next render, which regenerates only the lines that name the term.")}
    <div class="panel table-wrap"><table class="list pron"><thead><tr><th>Term</th><th class="hide-sm">Respelling</th><th>Say as</th><th class="hide-sm">Note</th><th class="hide-sm right">Ch</th><th></th></tr></thead>
      <tbody>${pron || `<tr><td colspan="6" class="empty">None yet.</td></tr>`}</tbody></table></div>`;
}

// Names

const NAMES_UNSTABLE = 3;

function notePick(term) {
  const nm = S.data[routeKey(S.route)]?.extra;
  const t = nm?.terms.find((x) => x.term === term);
  (S.namePicks[S.route.slug] ||= {})[term] = t ? t.chapters : [];
  paint();
}

function listeningAt(sd) {
  const started = sd.chapters.filter((c) => c.audio && store.get(`pos:${c.audio.url}`, 0) > 5).map((c) => c.number);
  return started.length ? Math.max(...started) : 0;
}

function nameOptions(t, slug, busy, screens) {
  const o = t.options;
  const silent = o && o.candidates.every((c) => !c.media);
  const unscreened = o && !silent && o.candidates.some((c) => !c.steady && c.say !== t.term);
  const get = busy ? `<span class="small muted nowrap">working…</span>`
    : (silent ? `<button class="sm" data-act="name-options" data-term="${esc(t.term)}" data-again="1">Say them</button>`
      : !screens || !o ? "" : `<button class="sm" data-act="name-options" data-term="${esc(t.term)}" data-again="1" title="Say every option again in eight lines with new seeds. The takes count with the earlier ones, so the count gets surer.">${unscreened ? "Screen them" : "Screen again"}</button>`)
      + `<button class="sm" data-act="name-options" data-term="${esc(t.term)}">${o ? "New options" : "Get options"}</button>`;
  if (!o) return `<div class="row tight"><span class="small muted grow">No options yet. A Claude pass proposes respellings, and the voice says each one in a line of the script.</span>${get}</div>`;
  const current = t.say || t.term;
  const rows = o.candidates.map((c) => {
    const isCurrent = c.say === current;
    const use = isCurrent ? `<span class="small muted nowrap">in use</span>`
      : c.offered ? `<button class="sm" data-act="name-use" data-term="${esc(t.term)}" data-say="${esc(c.say)}">Use this</button>`
        : `<span class="small muted nowrap">clip not usual</span>`;
    const screened = (!c.steady ? ""
      : `<div class="tr" title="A render takes a take that adds a sound again, up to five times, so this is about how many first takes it will make twice.">${c.steady[0]} of ${c.steady[1]} takes say it without an added sound</div>`
        + (!c.alike ? "" : `<div class="tr${10 * c.alike[0] < 6 * c.steady[0] ? " off" : ""}" title="By both recognizers. This counts takes that sound alike. It can't tell whether they sound right, so listen to the clip.">${c.alike[0]} of those ${c.steady[0]} say it the same way as most${c.typical ? ", and this clip is one of them" : ""}</div>`)
        + (c.typical ? "" : `<div class="tr off">This clip is not how it is usually said</div>`))
      + (isCurrent && t.held && t.adds && t.adds[1]
        ? `<div class="tr${t.unsteady ? " off" : ""}">In the chapters, ${t.adds[1] - t.adds[0]} of ${t.adds[1]} takes say it without an added sound</div>` : "");
    return `<div class="cand${isCurrent ? " chosen" : ""}">
      ${c.media ? playBtn(c.media.url, `${t.term} as ${c.say}`) : `<span class="small muted">no clip</span>`}
      <div><div>${esc(c.say)}${c.say === t.term ? " · as written" : ""}</div>
        ${c.why && c.say !== t.term ? `<div class="tr">${esc(c.why)}</div>` : ""}
        ${c.heard ? `<div class="tr">heard as: ${esc(c.heard)}</div>` : ""}${screened}</div>
      <div class="btns">${use}</div></div>`;
  }).join("");
  return `<div class="small muted">${o.voice ? `Said by ${esc(o.voice)} in ` : "In "}chapter ${esc(o.line?.chapter)}: ${esc(o.line?.text)}</div>
    ${rows}<div class="row tight" style="margin-top:6px"><span class="grow"></span>${get}</div>`;
}

function namesTab(nm, sd, slug) {
  if (!nm) return `<div class="empty">Loading…</div>`;
  const jobs = (S.state?.jobs || []).filter((j) => j.slug === slug && (j.status === "queued" || j.status === "running"));
  const working = new Set(jobs.filter((j) => j.kind === "say-options").map((j) => j.meta?.term));
  const saving = new Set(jobs.filter((j) => j.kind === "say-as").map((j) => j.meta?.term));
  const ways = (t) => (t.ways ? t.ways.count : t.spellings);
  const shown = S.namesAll ? nm.terms : nm.terms.filter((t) => ways(t) >= NAMES_UNSTABLE || t.options || t.say);
  const cards = shown.map((t) => {
    const i = nm.terms.indexOf(t);
    const top = t.top.map(([s, n]) => `${esc(s)} <span class="muted">${n}</span>`).join(" · ");
    const w = t.ways;
    const sounds = w ? w.ways.map(([s, n]) => `<span class="mono">${esc(s)}</span> <span class="muted">${n}</span>`).join(" · ") : "";
    const adds = t.held && t.adds && t.adds[1] ? t.adds : null;
    const unsteady = Boolean(adds && t.unsteady);
    const tenths = adds ? Math.round(10 * adds[0] / adds[1]) : 0;
    const share = !adds ? "" : adds[0] === adds[1] ? "every one of them" : tenths > 9 ? "nearly all of them" : `about ${tenths} in 10`;
    const warn = unsteady
      ? `The voice adds a sound to this spelling in ${adds[0]} of the ${adds[1]} takes that say it, ${share}, so the spelling is the likely fault. A render takes such a take again, up to twice, and at this rate some stay. Try other spellings, and listen to the one you pick: its count says how steadily it is said, not that it is said right.`
      : "";
    const waiting = t.held ? t.waiting || 0 : 0;
    const said = saving.has(t.term) ? `<span class="small muted nowrap">saving…</span>`
      : (working.has(t.term) ? "" : `<button class="sm" data-act="name-hear" data-term="${esc(t.term)}" title="Add this spelling to the options and have the voice say it">Hear it</button>`)
        + `<button class="sm" data-act="name-say" data-term="${esc(t.term)}" title="Use this spelling from the next render on">Save</button>`
        + (t.say ? `<button class="sm danger" data-act="name-use" data-term="${esc(t.term)}" data-say="${esc(t.term)}">Read as written</button>` : "");
    return `<details class="char" data-key="name:${esc(t.term)}" data-name-row data-term="${esc(t.term)}">
      <summary><span class="name">${esc(t.term)}</span>
        ${w ? `<span class="tag">${plural(w.count, "way")}</span>` : t.spellings ? `<span class="tag">${plural(t.spellings, "spelling")}</span>` : ""}
        <span class="small muted hide-sm">${adds ? `${adds[0]} of ${adds[1]} takes add a sound` : w ? `${w.usual} of ${w.said} takes sound alike to the check` : t.heard ? `heard ${t.heard} times, ${t.as_written} as sent` : "not heard yet"}</span>
        <span class="grow"></span>
        ${t.say ? `<span class="pill ${unsteady ? "review" : "approved"}">${esc(t.say)}${unsteady ? " · unsteady" : ""}</span>` : t.options ? `<span class="pill auto">options</span>` : ""}
      </summary>
      ${lazyBody(`name:${t.term}`, () => `${warn ? `<div class="notice warn small">${warn}</div>` : ""}
        ${w ? `<div class="small"><b>Said as.</b> ${sounds}${w.count > w.ways.length ? ` · and ${w.count - w.ways.length} more` : ""}</div>` : ""}
        ${t.heard ? `<div class="small"><b>Written as.</b> ${top}${t.spellings > t.top.length ? ` · and ${t.spellings - t.top.length} more` : ""}</div>` : ""}
        ${t.held ? `<div class="small muted">The take check holds every take of this name to its spelling. A take in which both recognizers hear a sound the spelling doesn't have, such as an added syllable, is taken again by a render.${adds ? ` ${adds[0]} of ${adds[1]} takes add one` : " No take has been judged by this rule yet"}${waiting > 0 ? `, and ${plural(waiting, "chapter")} ${waiting === 1 ? "is" : "are"} still to be judged by it.` : "."}</div>` : ""}
        ${t.respelling ? `<div class="small"><b>Bible.</b> <span class="mono">${esc(t.respelling)}</span></div>` : ""}
        ${nameOptions(t, slug, working.has(t.term), nm.screens)}
        <div class="row tight" style="margin-top:8px"><input id="name-say-${i}" data-name-say placeholder="or type a spelling to hear or save" value="${esc(t.say)}" maxlength="120" class="grow" style="min-width:160px">${said}</div>`)}</details>`;
  }).join("");
  const picked = Object.keys(S.namePicks[slug] || {});
  const chapters = [...new Set(picked.flatMap((term) => S.namePicks[slug][term]))];
  const heard = listeningAt(sd);
  const typed = store.get(`names-at:${slug}`, null) || {};
  const at = typed.heard === heard ? Number(typed.at) || heard : Math.max(Number(typed.at) || 0, heard);
  const order = chapters.sort((a, b) => a - b);
  const pass = picked.length ? `<div class="panel pad" style="margin-bottom:12px">
      <div>You changed ${esc(picked.join(", "))}. ${order.length ? `${plural(order.length, "chapter")} ${order.length === 1 ? "has" : "have"} takes that say ${picked.length === 1 ? "it" : "them"}. The chapters from the one you are on go first.` : "No rendered chapter says them yet."}</div>
      <div class="row tight" style="margin-top:8px">${order.length ? `<label class="small">I am on chapter <input id="names-at" type="number" min="1" value="${at || ""}" style="width:5em"></label>
        <button class="sm primary" data-act="names-render" data-heard="${heard}" data-chapters="${esc(JSON.stringify(order))}">Render them when the queue is empty</button>` : ""}
      <button class="sm ghost" data-act="names-forget">Not now</button></div></div>` : "";
  const missing = nm.chapters.without.length;
  return `${pass}<p class="small muted">How the takes said each name, over ${plural(nm.chapters.with.length, "chapter")}.${missing ? ` ${plural(missing, "chapter")} ${missing === 1 ? "has" : "have"} takes that an older check heard without names: ${esc(rangeText(nm.chapters.without))}.` : ""}</p>
    ${how("names", "The ways are sorted by sound, in phonetic letters, and a name whose takes have not been heard for sound yet shows how the recognizer wrote it. The sorting is a hint: in a listening check it agreed with the ear on about six clips in ten, so listen before you change a name. A name with a spelling of yours also shows how many takes add a sound to that spelling, and that count held up in a listening check: 23 of 25 such takes sounded wrong.")}
    <div class="row" style="margin-bottom:12px"><span class="muted small grow">${shown.length} of ${plural(nm.terms.length, "name")}</span>
      <div class="filters"><button class="${S.namesAll ? "" : "on"}" data-act="names-all" data-all="0">${NAMES_UNSTABLE} ways or more</button><button class="${S.namesAll ? "on" : ""}" data-act="names-all" data-all="1">all</button></div></div>
    <div class="panel">${cards || `<div class="empty">No name has been heard yet. A render or a take check records them.</div>`}</div>`;
}

function pronEditRow(p) {
  const draft = S.pronDraft[p.term] || {};
  const val = (k, fallback) => esc(draft[k] ?? fallback ?? "");
  return `<tr class="editing" data-pron-row data-term="${esc(p.term)}"><td colspan="6"><div class="pron-edit">
      ${p.term ? `<div><b>${esc(p.term)}</b>${p.respelling ? ` <span class="mono small muted">${esc(p.respelling)}</span>` : ""}</div>`
        : `<label>Term <input data-input="pron" data-pron="term" value="${val("term")}" placeholder="as the text spells it" maxlength="80"></label>`}
      <label>Say as <input data-input="pron" data-pron="say" value="${val("say", p.say)}" placeholder="the spelling the voice reads" maxlength="120"></label>
      <label>Note <input data-input="pron" data-pron="note" value="${val("note", p.note)}" maxlength="300"></label>
      <div class="row tight">
        <button class="sm primary" data-act="pron-save">Save</button>
        ${p.say ? `<button class="sm danger" data-act="pron-clear">Remove override</button>` : ""}
        <button class="sm ghost" data-act="pron-cancel">Cancel</button>
      </div></div></td></tr>`;
}

// What a row of the Bible tab says in its body, by the row's key, for a search that reads the bodies too
const BIBLE_TEXT = new WeakMap();

function bibleText(b) {
  let text = BIBLE_TEXT.get(b);
  if (text) return text;
  text = new Map();
  const looks = (x) => (x.look || []).map((f) => `${f.text} ${f.quote || ""}`);
  for (const c of b.characters) {
    text.set(`char:${c.id}`, [c.role, c.description, c.bio, c.voice_brief, ...(c.facts || []).map((f) => f.text),
      ...looks(c), ...(c.appearances || []).flatMap(looks)].join(" ").toLowerCase());
  }
  for (const s of b.settings) text.set(`place:${s.id}`, [s.description, ...looks(s)].join(" ").toLowerCase());
  BIBLE_TEXT.set(b, text);
  return text;
}

function applyFilters() {
  const q = S.bibleQ.toLowerCase().trim();
  const b = S.route.tab === "bible" ? S.data[routeKey(S.route)]?.extra : null;
  const text = q && S.bibleText && b ? bibleText(b) : null;
  const art = (d) => S.bibleArt === "all" || (S.bibleArt === "fresh" ? "fresh" in d.dataset
    : S.bibleArt === "none" ? d.dataset.art === "none" : !["none", "approved"].includes(d.dataset.art));
  $$("details.char[data-search]").forEach((d) => {
    const found = !q || d.dataset.search.includes(q) || !!(text && (text.get(d.dataset.key) || "").includes(q));
    // a setting has no importance, so the importance filter leaves it
    d.hidden = !found || !art(d) || (S.bibleImp !== "all" && "imp" in d.dataset && d.dataset.imp !== S.bibleImp);
  });
  $$(".line[data-speaker]").forEach((l) => { l.hidden = !!S.spk && l.dataset.speaker !== S.spk; });
  $$("button.chip[data-act=spk]").forEach((b) => b.classList.toggle("off", !!S.spk && b.dataset.id !== S.spk));
}

// Jobs

VIEWS.jobs = () => {
  document.title = "Jobs · Serial Audio";
  const st = S.state;
  if (!st) return `<div class="empty">Loading…</div>`;
  const run = st.jobs.filter((j) => j.status === "running");
  const queued = st.jobs.filter((j) => j.status === "queued");
  const done = st.jobs.filter((j) => FINISHED.has(j.status));
  const c = st.comfy || {};
  const est = queued.reduce((t, j) => t + (j.estimate || 0), 0);
  const ids = new Set(queued.map((j) => j.id));
  for (const id of [...S.qsel]) if (!ids.has(id)) S.qsel.delete(id);
  const picked = S.qsel.size;
  // the cluster says when the queue ends, and one machine only how long its renders take
  const outlook = !queued.length ? ""
    : st.queue_end_in != null ? `, all done about ${clockIn(st.queue_end_in)}, in ${span(st.queue_end_in)}`
      : st.executor !== "nomad" && est ? `, renders about ${span(est)}` : "";
  const late = queued.findIndex(lateJob);
  const rows = queued.map((j, i) => (i === late && i > 0
    ? `<div class="qsplit">Backlog work, which starts when no job that is not backlog work runs or waits</div>` : "") + jobRow(j));
  const bar = queued.length < 2 ? "" : `<div class="qbar">
      <label class="inline"><input type="checkbox" data-change="qsel-all" ${picked === queued.length ? "checked" : ""} aria-label="Select every queued job"> <span class="small">${picked ? `${picked} selected` : "Select"}</span></label>
      ${picked ? `<button class="sm" data-act="queue-move" data-to="top">Move to top</button>
        <button class="sm" data-act="queue-move" data-to="bottom">Move to bottom</button>
        <button class="sm danger" data-act="queue-cancel">Cancel ${picked}</button>` : `<span class="small muted">Drag a job by its handle, or select several and move them together.</span>`}
    </div>`;
  const failed = done.filter((j) => FAILED.has(j.status));
  const shown = S.finished === "failed" ? failed : done;
  return `<div class="page-head"><div><h1>Jobs</h1>
      ${how("jobs", st.executor === "nomad"
        ? "Renders, casting and the Claude passes run on the Nomad cluster, on whichever worker offers them. Jobs on different chapters or workers run side by side, and a worker runs one GPU job at a time. Quick library jobs run here."
        : "Heavy jobs run one at a time and wait for anything else using the pipeline, including runs started outside the app. Quick jobs, such as picking a voice or importing a page, run straight away.")}</div></div>
    ${st.executor === "nomad" ? workersPanel(st) : `<div class="panel pad machine">
      <div class="stat"><b><span class="pill ${c.up ? "done" : "down"}">${c.up ? "up" : "down"}</span></b><span>ComfyUI${c.version ? ` ${esc(c.version)}` : ""}</span></div>
      <div class="stat"><b>${c.up ? `${c.running || 0} running, ${c.pending || 0} waiting` : "not reachable"}</b><span>ComfyUI prompts</span></div>
      <div class="stat"><b>${gb(c.ram_free)} of ${gb(c.ram_total)}</b><span>RAM free</span></div>
      <div class="stat"><b>${gb(c.vram_free)} of ${gb(c.vram_total)}</b><span>VRAM free</span></div>
      <div class="stat"><b>${st.minutes_per_line} min</b><span>render time per script line</span></div>
    </div>`}
    <div class="section-head"><h2>Now</h2></div>
    <div class="panel">${[...run.map(jobRow), ...st.external.map(externalRow)].join("") || `<div class="empty">Nothing is running.</div>`}</div>
    <div class="section-head"><h2>Queue <span class="muted small">${queued.length ? `${plural(queued.length, "job")}${esc(outlook)}` : ""}</span></h2>
      <button class="sm" data-act="queue-hold" data-paused="${st.paused ? 0 : 1}">${st.paused ? "Resume the queue" : "Hold the queue"}</button></div>
    ${st.paused ? `<div class="notice warn" style="margin-bottom:10px">The queue is on hold. Heavy jobs wait until you resume it. Quick jobs still run.</div>` : ""}
    <div class="panel" id="queue">${bar}${rows.join("") || `<div class="empty">The queue is empty.</div>`}</div>
    <div class="section-head"><h2>Finished</h2>
      <div class="row tight">
        ${failed.length || S.finished === "failed" ? `<div class="filters"><button class="${S.finished === "all" ? "on" : ""}" data-act="finished" data-show="all">all</button><button class="${S.finished === "failed" ? "on" : ""}" data-act="finished" data-show="failed">failed ${failed.length}</button></div>` : ""}
        ${st.finished_total > done.length ? `<button class="sm ghost" data-act="history-all">Show all ${st.finished_total}</button>` : ""}
        ${done.length ? `<button class="sm ghost" data-act="jobs-clear">Clear finished</button>` : ""}
      </div></div>
    <div class="panel">${shown.map(jobRow).join("") || `<div class="empty">${done.length ? "None of these jobs failed." : "No finished jobs yet."}</div>`}</div>`;
};

function progressRow(p) {
  const { pct, eta } = progressBits(p);
  return `<div class="prog"><div class="bar${pct == null ? " indet" : ""}"><i style="width:${pct ?? 0}%"></i></div>
    <div class="meta"><span>${esc(p.detail || p.phase || "")}</span><span>${pct != null ? `${pct}%` : ""}${eta ? ` · ${eta}` : ""}</span></div></div>`;
}

function workersPanel(st) {
  const n = st.nomad || {};
  const running = st.jobs.filter((j) => j.status === "running");
  const cells = (st.workers || []).map((w) => {
    const job = running.find((j) => (j.nomad?.node || j.nomad?.target) === w.name);
    const up = w.status === "ready";
    const held = up && w.held;
    const state = held ? (job ? "finishing" : "on hold")
      : !w.ready ? (!up ? w.status : w.busy ? "busy" : "not taking jobs") : job ? "working" : "idle";
    const pill = held ? (job ? "running" : "stopped") : !w.ready ? "down" : job ? "running" : "done";
    const hold = (label, on, back, title) => `<button class="sm" data-act="node-hold" data-node="${esc(w.name)}" data-held="${on}" data-back="${back}" title="${title}">${label}</button>`;
    const btns = w.held ? hold("Resume", 0, 0, "Send this node jobs again.")
      : hold("Hold", 1, 0, "Send this node no job until you resume it. Its running job carries on.")
        + (up ? hold("Going offline", 1, 1, "Let this node finish its job and send it no new one. The hold ends by itself when the node is back.") : "");
    const note = !w.held ? "" : ` · ${w.until_back ? "on hold until it is back" : "on hold until you resume it"}`;
    return `<div class="stat"><b><span class="pill ${pill}">${esc(state)}</span></b>`
      + `<span>${esc(w.name)} · ${esc(w.classes.join(", "))}${job ? ` · ${esc(job.title)}` : ""}${note}</span>`
      + `<div class="row tight node-btns">${btns}</div></div>`;
  });
  if (n.up === false) cells.unshift(`<div class="stat"><b><span class="pill down">down</span></b><span>Nomad: ${esc(n.error || "not reachable")}</span></div>`);
  else if (!cells.length) cells.push(`<div class="stat"><b>none</b><span>No Nomad worker offers serial_audio jobs yet</span></div>`);
  cells.push(`<div class="stat"><b>${span(st.minutes_per_line * 200 * 60)}</b><span>to render a new chapter of 200 lines</span></div>`);
  return `<div class="panel pad machine">${cells.join("")}</div>`;
}

// Whether a queued job is backlog work that has not started, which the queue lists after every other job.
const lateJob = (j) => !!j.backlog && !j.nomad;

const TOP_ICON = `<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path fill="currentColor" d="M3 2h10v1.8H3zM8 5.2l5 6.3H3z"/></svg>`;
const BOTTOM_ICON = `<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path fill="currentColor" d="M3 12.2h10V14H3zM8 10.8L3 4.5h10z"/></svg>`;
const GRIP_ICON = `<svg viewBox="0 0 10 16" width="10" height="16" aria-hidden="true" fill="currentColor">${[3, 8, 13].map((y) => `<circle cx="2.5" cy="${y}" r="1.4"/><circle cx="7.5" cy="${y}" r="1.4"/>`).join("")}</svg>`;

function jobRow(j) {
  const meta = [];
  if (j.slug) meta.push(esc(S.state.serial_names?.[j.slug] || j.slug));
  if (j.status === "queued") {
    meta.push(`queued ${esc(when(j.created))}`);
    if (j.estimate) meta.push(`about ${span(j.estimate)}${j.on ? ` on ${esc(j.on)}` : ""}`);
    if (j.end_in != null) meta.push(`done about ${esc(clockIn(j.end_in))}`);
    if (j.note) meta.push(esc(j.note));
    if (j.wait) meta.push(`<span class="wait">${esc(j.wait)}</span>`);
  } else if (j.status === "running" && !j.started) {
    meta.push(j.nomad?.dispatched_at ? `sent to the cluster ${esc(when(j.nomad.dispatched_at))}` : "sending to the cluster");
  } else if (j.status === "running") {
    meta.push(`started ${esc(when(j.started))}, running ${span(elapsed(j.started))}`
      + (j.nomad?.node ? ` on ${esc(j.nomad.node)}` : ""));
    if (j.progress?.eta) meta.push(`done about ${esc(clockIn(j.progress.eta))}`);
  } else {
    meta.push(esc(when(j.finished || j.created)));
    if (j.started && j.finished) meta.push(`took ${span(elapsed(j.started, j.finished))}`);
    if (j.exit_code != null && j.exit_code !== 0) meta.push(`exit code ${esc(j.exit_code)}`);
    if (j.note) meta.push(esc(j.note));
  }
  if (j.status === "running" && j.stopping) {
    const how = j.nomad?.requeue === "hold" ? "pausing" : j.nomad?.requeue === "now" ? "stopping, then queued again" : "stopping";
    meta.push(`<span class="wait">${how}</span>`);
  }
  const id = esc(j.id);
  const paused = j.status === "queued" && !!j.paused;
  const log = `<button class="sm" data-act="job-log" data-id="${id}" data-title="${esc(j.title)}">Log</button>`;
  let btns = "";
  if (j.status === "running") {
    const pause = j.pausable && !j.stopping ? `<button class="sm" data-act="job-pause" data-id="${id}" title="Stop this job where it is and keep it in the queue until you resume it. It keeps what it has made.">Pause</button>` : "";
    btns = log + pause + `<button class="sm danger" data-act="job-stop" data-id="${id}" data-title="${esc(j.title)}" data-kind="${esc(j.kind)}" data-comfy="${j.comfy ? 1 : 0}" data-engine="${esc(j.meta?.engine || "")}" data-nomad="${j.nomad ? 1 : 0}" data-stopping="${j.stopping ? 1 : 0}">Stop</button>`;
  } else if (j.status === "queued") {
    const move = (to, label, icon) => `<button class="icon" data-act="queue-move" data-to="${to}" data-id="${id}" title="${label}" aria-label="${label}">${icon}</button>`;
    btns = (paused ? `<button class="sm primary" data-act="job-resume" data-id="${id}">Resume</button>` : "")
      + move("top", "Move to the top", TOP_ICON) + move("up", "Move up", "▲") + move("down", "Move down", "▼")
      + move("bottom", "Move to the bottom", BOTTOM_ICON)
      + `<button class="sm" data-act="job-cancel" data-id="${id}">Cancel</button>`;
  } else btns = (j.started ? log : "") + `<button class="sm" data-act="job-retry" data-id="${id}">Run again</button>`;
  const pick = j.status !== "queued" ? "" : `<div class="pick"><span class="grip" data-grip title="Drag to move">${GRIP_ICON}</span>`
    + `<input type="checkbox" data-change="qsel" data-id="${id}" ${S.qsel.has(j.id) ? "checked" : ""} aria-label="Select ${esc(j.title)}"></div>`;
  return `<div class="job${pick ? ` queued${S.qsel.has(j.id) ? " sel" : ""}` : ""}${j.status === "running" ? " running" : ""}" data-id="${id}" data-late="${lateJob(j) ? 1 : 0}">
      ${pick}
      <div><div class="row tight"><span class="pill ${paused ? "stopped" : esc(j.status)}">${paused ? "paused" : esc(j.status)}</span><span class="title">${esc(j.title)}</span>${j.backlog ? `<span class="tag" title="Backlog work starts only when no job that is not backlog work runs or waits.">backlog</span>` : ""}</div>
        <div class="meta">${meta.join(" · ")}</div></div>
      <div class="btns">${btns}</div>
      ${j.status === "running" && j.progress ? progressRow(j.progress) : ""}
    </div>`;
}

function externalRow(e) {
  const title = e.kind === "script" ? `Script ${baseName(e.script)}` : `${cap(e.kind)}${e.chapter ? ` chapter ${e.chapter}` : ""}`;
  const meta = [e.slug, "started outside the app", `pid ${e.pid}`, e.started ? `since ${when(new Date(e.started * 1000).toISOString())}` : "",
    e.kind === "script" ? "it runs pipeline commands, so heavy jobs wait for it" : ""].filter(Boolean);
  const link = e.slug && e.chapter ? `<button class="sm" data-act="goto-log" data-slug="${esc(e.slug)}" data-n="${e.chapter}">Log</button>` : "";
  return `<div class="job">
      <div><div class="row tight"><span class="pill running">outside</span><span class="title">${esc(title)}</span></div>
        <div class="meta">${meta.map(esc).join(" · ")}</div></div>
      <div class="btns">${link}</div>
      ${e.progress ? progressRow(e.progress) : ""}
    </div>`;
}

// Actions

const ACT = {
  play: (el) => play(el.dataset.url, el.dataset.title, el.dataset.resume === "1", el.dataset.artist),
  "pl-skip": (el) => { P.audio.currentTime = Math.max(0, P.audio.currentTime + Number(el.dataset.by)); },
  "pl-close": () => {
    savePos(true);
    P.audio.pause();
    P.audio.removeAttribute("src");
    P.audio.load();
    P.url = null;
    $("#player").hidden = true;
    document.body.classList.remove("playing");
    markPlaying();
  },
  "dlg-close": () => $("#dlg").close(),
  "log-close": closeLog,
  "sel-none": () => { selFor(S.route.slug).clear(); paint(); },
  "short-title": () => openShortTitle(S.data[routeKey(S.route)].serial, S.route.slug),
  "save-folder": async (el) => {
    const slug = S.route.slug;
    const sd = S.data[routeKey(S.route)].serial;
    let root;
    try {
      root = await bookRoot();
    } catch (err) {
      if (err.name === "AbortError") return;
      throw err;
    }
    el.disabled = true;
    try {
      if (savedElsewhere(slug, sd)) el.textContent = "Moving the saved chapters…";
      // a move that fails doesn't keep the new chapters from being saved, and the next press tries it again
      let moved = 0;
      let stuck = null;
      try {
        moved = await moveSaved(root, slug, sd);
      } catch (err) {
        stuck = err;
      }
      const n = await saveChapters(root, slug, sd, (i, total) => { el.textContent = `Saving ${i} of ${total}…`; });
      const where = `${root.name}/${sd.folder}. Update the library in the audiobook player.`;
      if (stuck) throw new Error(`${n ? `Saved ${plural(n, "chapter")} to ${root.name}/${sd.folder}. ` : ""}The chapters saved earlier could not be moved there: ${stuck.message}`);
      toast(n ? `Saved ${plural(n, "chapter")} to ${where}` : moved ? `Moved ${plural(moved, "chapter")} to ${where}` : "Nothing new to save");
    } finally {
      paint();
    }
  },
  "sel-next": (el) => {
    const sd = S.data[routeKey(S.route)].serial;
    const sel = selFor(S.route.slug);
    sel.clear();
    sd.chapters.filter((c) => c.status !== "rendered" && !chapterBusy(S.route.slug, c.number, "render"))
      .slice(0, Number(el.dataset.count)).forEach((c) => sel.add(c.number));
    paint();
  },
  filter: (el) => { S.filter[S.route.slug] = el.dataset.status; paint(); },
  part: (el) => {
    const slug = S.route.slug;
    const folds = foldsFor(S.data[routeKey(S.route)].serial, slug);
    const part = el.dataset.part;
    if (folds.has(part)) folds.delete(part);
    else folds.add(part);
    store.set(`folds:${slug}`, { ...store.get(`folds:${slug}`, {}), [part]: folds.has(part) });
    paint();
  },
  "ch-jump": (el) => {
    const slug = S.route.slug;
    const sd = S.data[routeKey(S.route)].serial;
    const c = sd.chapters.find((x) => x.number === Number(el.dataset.n));
    if (!c) return;
    S.filter[slug] = "all";
    foldsFor(sd, slug).delete(String(c.part));
    paint();
    $(`tr[data-row="${c.number}"]`)?.scrollIntoView({ block: "center" });
  },
  process: () => openProcess(S.route.slug),
  "next-step": (el) => nextStep(S.route.slug, Number(el.dataset.n)),
  job: async (el) => {
    if (el.dataset.confirm && !confirm(el.dataset.confirm)) return;
    await queue([{ kind: el.dataset.kind, params: JSON.parse(el.dataset.params) }]);
  },
  "ch-tab": (el) => { S.chTab = el.dataset.tab; store.set("chTab", S.chTab); paint(); },
  spk: (el) => { S.spk = el.dataset.id && S.spk !== el.dataset.id ? el.dataset.id : null; applyFilters(); },
  expand: (el) => {
    const open = el.classList.toggle("open");
    if (!el.dataset.key) return;
    if (open) OPEN.add(el.dataset.key);
    else OPEN.delete(el.dataset.key);
  },
  pick:(el) => queue([{ kind: "pick-voice", params: {
    slug: S.route.slug, character: el.dataset.id, seed: Number(el.dataset.seed), approve: el.dataset.approve === "1",
    round: el.dataset.round || undefined,
  } }]),
  recast: (el) => {
    const v = S.data[routeKey(S.route)].extra;
    openRecast(S.route.slug, v.voices.find((x) => x.id === el.dataset.id), v.next_seed);
  },
  "cast-open": (el) => {
    const v = S.data[routeKey(S.route)].extra;
    openCast(S.route.slug, el.dataset.mode === "sel" ? [...uselFor(S.route.slug)] : [], v);
  },
  "copy-voice-open": (el) => openCopyVoice(S.route.slug, el.dataset.id || [...uselFor(S.route.slug)][0],
    S.data[routeKey(S.route)].extra),
  "bible-imp": (el) => { S.bibleImp = el.dataset.imp; paint(); },
  "bible-art": (el) => { S.bibleArt = el.dataset.art; paint(); },
  zoom: (el) => {
    const seen = new Set();
    ZOOM.list = $$("[data-act=zoom]", el.closest(".art") || el.parentElement).map((a) => ({ url: a.getAttribute("href"), caption: a.dataset.caption || "" }))
      .filter((it) => !seen.has(it.url) && seen.add(it.url));
    ZOOM.at = Math.max(0, ZOOM.list.findIndex((it) => it.url === el.getAttribute("href")));
    showZoom();
    $("#zoomdlg").showModal();
  },
  "zoom-step": (el) => zoomStep(Number(el.dataset.by)),
  "zoom-close": () => $("#zoomdlg").close(),
  "draw-open": (el) => openDraw(S.route.slug, el.dataset.key, S.data[routeKey(S.route)].extra),
  "bible-style": (el) => { store.set(`style:${S.route.slug}`, el.dataset.style); paint(); },
  "pick-image": (el) => queue([{ kind: "pick-image", params: { slug: S.route.slug, subject: el.dataset.key, seed: Number(el.dataset.seed),
    style: shownStyle(S.data[routeKey(S.route)].extra, S.route.slug) || undefined } }]),
  "names-all": (el) => { S.namesAll = el.dataset.all === "1"; paint(); },
  "name-options": async (el) => {
    const params = { slug: S.route.slug, term: el.dataset.term, ...storedLLM(), ...(el.dataset.again ? { render_only: true } : {}) };
    await queue([{ kind: "say-options", params }]);
    paint();
  },
  "name-use": async (el) => {
    const { term, say } = el.dataset;
    const params = say === term ? { slug: S.route.slug, term, clear: true } : { slug: S.route.slug, term, say };
    await queue([{ kind: "say-as", params }]);
    notePick(term);
  },
  "name-hear": async (el) => {
    const term = el.dataset.term;
    const say = el.closest("[data-name-row]").querySelector("[data-name-say]").value.trim();
    if (!say) throw new Error("Type the spelling the voice should try");
    await queue([{ kind: "say-options", params: { slug: S.route.slug, term, say } }]);
    paint();
  },
  "name-say": async (el) => {
    const term = el.dataset.term;
    const say = el.closest("[data-name-row]").querySelector("[data-name-say]").value.trim();
    if (!say) throw new Error("Type the spelling the voice should read");
    if (say === term) throw new Error("That is the name as written. Use Read as written to remove an override");
    await queue([{ kind: "say-as", params: { slug: S.route.slug, term, say } }]);
    notePick(term);
  },
  "names-render": async (el) => {
    const at = Number($("#names-at")?.value) || 0;
    if (at) store.set(`names-at:${S.route.slug}`, { at, heard: Number(el.dataset.heard) || 0 });
    const all = JSON.parse(el.dataset.chapters);
    const order = [...all.filter((n) => n >= at), ...all.filter((n) => n < at)];
    const jobs = order.map((n) => ({ kind: "render", params: { slug: S.route.slug, chapter: n, backlog: true } }));
    await queue(jobs);
    delete S.namePicks[S.route.slug];
    paint();
  },
  "names-forget": () => { delete S.namePicks[S.route.slug]; paint(); },
  "pron-edit": (el) => {
    S.pronEdit = el.dataset.term;
    paint();
    $(`[data-pron-row] [data-pron=${S.pronEdit ? "say" : "term"}]`)?.focus();
  },
  "pron-cancel": () => { delete S.pronDraft[S.pronEdit]; S.pronEdit = null; paint(); },
  "pron-save": async (el) => {
    const row = el.closest("[data-pron-row]");
    const val = (k) => row.querySelector(`[data-pron=${k}]`)?.value.trim() ?? "";
    const term = row.dataset.term || val("term");
    const say = val("say");
    if (!term) throw new Error("Type the term as the text spells it");
    if (!say) throw new Error("Type the spelling the voice should read, or use Remove override");
    const note = val("note");
    const params = { slug: S.route.slug, term, say, ...(row.dataset.term || note ? { note } : {}) };
    await queue([{ kind: "say-as", params }]);
    delete S.pronDraft[row.dataset.term];
    S.pronEdit = null;
    paint();
  },
  "pron-clear": async (el) => {
    const term = el.closest("[data-pron-row]").dataset.term;
    if (!confirm(`Remove the override for ${term}? From the next render the voice reads it as written.`)) return;
    await queue([{ kind: "say-as", params: { slug: S.route.slug, term, clear: true } }]);
    delete S.pronDraft[term];
    S.pronEdit = null;
    paint();
  },
  "add-rr": async () => {
    const url = $("#rr-url").value.trim();
    if (!url) throw new Error("Paste a Royal Road fiction URL or id");
    await queue([{ kind: "add-royalroad", params: { url, slug: $("#rr-slug").value.trim() || undefined, chapters: $("#rr-chapters").value } }]);
  },
  "add-epub": async () => {
    const file = S.epubFile;
    if (!file) throw new Error("Pick an EPUB file");
    const up = await upload(null, file);
    await queue([{ kind: "add-epub", params: { file: up.name, slug: $("#epub-slug").value.trim() || undefined } }]);
    S.epubFile = null;
    paint();
  },
  "fetch-new": (el) => queue([{ kind: "fetch", params: { slug: el.dataset.slug, chapters: "new", limit: Number($("#fetch-limit").value) || 5 } }]),
  "import-clear": (el) => { S.imports[el.dataset.slug] = []; paint(); },
  "import-go": async (el) => {
    const slug = el.dataset.slug;
    const items = S.imports[slug] || [];
    const missing = items.filter((it) => !it.n);
    if (missing.length) throw new Error(`Give a chapter number for ${missing.map((it) => it.file.name).join(", ")}`);
    const force = $("#import-force")?.checked || false;
    const sd = S.data[routeKey(S.route)].serial;
    const rows = $("#import-process")?.checked ? importRows(sd, items, force) : [];
    const gaps = rows.length ? bibleGaps(sd, rows.map((c) => c.number)) : [];
    if (gaps.length) {
      const one = gaps.length === 1;
      if (!confirm(`${one ? "Chapter" : "Chapters"} ${rangeText(gaps)} ${one ? "has" : "have"} no character pass, and this import doesn't process ${one ? "it" : "them"}. The bible for later chapters will miss ${one ? "its" : "their"} characters.\n\nImport and process anyway?`)) return;
    }
    el.disabled = true;
    const jobs = [];
    let processing = [];
    try {
      for (const it of items) {
        const up = await upload(slug, it.file);
        jobs.push({ kind: "fetch", params: { slug, chapter: it.n, html: up.name, force } });
      }
      if (rows.length) processing = await importProcessJobs(slug, rows);
    } finally {
      el.disabled = false;
    }
    // An import that fails skips only the jobs that need it, so the imports and the processing go in one request.
    await queue([...jobs, ...processing]);
    S.imports[slug] = [];
    paint();
  },
  "job-log": (el) => openLog(el.dataset.id, el.dataset.title),
  "job-stop": async (el) => {
    const d = { ...el.dataset };
    const extra = [];
    if (d.comfy === "1") extra.push("Its ComfyUI prompt is cancelled too.");
    if (d.kind === "render") extra.push(d.engine === "breeze" ? "Finished takes are kept for the next render." : "The render loses the progress it has made.");
    // An app without the flag would take the request for a plain stop, and a job that is stopping can't be asked
    // back a second time.
    const again = d.nomad === "1" && d.stopping !== "1" && !!S.state?.requeue;
    const held = needing(d.id).length;
    if (held) extra.push(`Stop also skips the ${plural(held, "queued job")} that ${held === 1 ? "needs" : "need"} it. Run again on it brings ${held === 1 ? "it" : "them"} back.`);
    if (again) extra.push(`Stop and queue again keeps the job's place in the queue${held ? ", and nothing is skipped" : ""}.`);
    openDialog({
      title: "Stop this job?",
      body: `<p><b>${esc(d.title)}</b></p>${extra.length ? `<p class="small muted">${esc(extra.join(" "))}</p>` : ""}`,
      cancel: "Keep running",
      submit: [...(again ? [["requeue", "Stop and queue again", ""]] : []), ["", "Stop", "danger"]],
      onSubmit: async (form, how) => {
        await post(`/api/jobs/${d.id}/cancel`, how === "requeue" ? { requeue: true } : {});
        await poll();
      },
    });
  },
  "job-pause": async (el) => { await post(`/api/jobs/${el.dataset.id}/pause`); await poll(); },
  "job-resume": async (el) => { await post(`/api/jobs/${el.dataset.id}/resume`); await poll(); },
  "job-cancel": async (el) => {
    const held = needing(el.dataset.id);
    if (held.length && !confirm(`${plural(held.length, "queued job")} ${held.length === 1 ? "needs" : "need"} this one and ${held.length === 1 ? "is" : "are"} skipped with it:\n${held.slice(0, 8).map((j) => j.title).join("\n")}${held.length > 8 ? "\n..." : ""}\n\nCancel it anyway?`)) return;
    await post(`/api/jobs/${el.dataset.id}/cancel`);
    await poll();
  },
  // A row's button moves that job, and a button of the selection bar moves every selected job.
  "queue-move": async (el) => {
    const ids = el.dataset.id ? [el.dataset.id] : [...S.qsel];
    if (!ids.length) return;
    await post("/api/queue/order", { ids, to: el.dataset.to });
    await poll();
  },
  "queue-cancel": async () => {
    const ids = [...S.qsel];
    const held = new Set(ids.flatMap((id) => needing(id).map((j) => j.id)).filter((id) => !S.qsel.has(id))).size;
    const more = held ? `\n\n${plural(held, "other queued job")} ${held === 1 ? "needs" : "need"} them and ${held === 1 ? "is" : "are"} skipped with them.` : "";
    if (!ids.length || !confirm(`Cancel the ${plural(ids.length, "selected job")}?${more}`)) return;
    const res = await post("/api/queue/cancel", { ids });
    S.qsel.clear();
    toast(`Cancelled ${plural(res.cancelled, "job")}`);
    await poll();
  },
  "job-retry": async (el) => {
    const res = await post(`/api/jobs/${el.dataset.id}/retry`);
    const had = (S.state?.jobs || []).some((j) => j.id === res.job.id);
    const back = res.revived ? `, with the ${plural(res.revived, "job")} that ${res.revived === 1 ? "was" : "were"} skipped for it` : "";
    toast(`${had ? "In the queue already" : "Queued"}: ${res.job.title}${back}`);
    await poll();
  },
  "jobs-clear": async () => { await post("/api/jobs/clear"); await poll(); },
  "history-all": async () => { S.allHistory = true; await poll(); },
  finished: (el) => { S.finished = el.dataset.show; paint(); },
  "queue-hold": async (el) => { await post("/api/queue/pause", { paused: el.dataset.paused === "1" }); await poll(); },
  "node-hold": async (el) => {
    const d = el.dataset;
    await post("/api/nodes/hold", { node: d.node, held: d.held === "1", until_back: d.back === "1" });
    await poll();
  },
  "goto-log": (el) => {
    S.chTab = "log";
    location.hash = `#/s/${el.dataset.slug}/c/${el.dataset.n}`;
  },
};

const CHANGE = {
  sel: (el) => {
    const sel = selFor(S.route.slug);
    const n = Number(el.dataset.n);
    if (el.checked) sel.add(n);
    else sel.delete(n);
    paint();
  },
  "sel-all": (el) => {
    const sd = S.data[routeKey(S.route)].serial;
    const sel = selFor(S.route.slug);
    // only what the list shows, so nothing in a folded volume is selected unseen
    shownChapters(sd, S.route.slug).forEach((c) => (el.checked ? sel.add(c.number) : sel.delete(c.number)));
    paint();
  },
  usel: (el) => {
    const sel = uselFor(S.route.slug);
    if (el.checked) sel.add(el.dataset.id);
    else sel.delete(el.dataset.id);
    paint();
  },
  qsel: (el) => {
    if (el.checked) S.qsel.add(el.dataset.id);
    else S.qsel.delete(el.dataset.id);
    paint();
  },
  "qsel-all": (el) => {
    S.qsel = new Set(el.checked ? (S.state?.jobs || []).filter((j) => j.status === "queued").map((j) => j.id) : []);
    paint();
  },
  "import-pick": async (el) => {
    const slug = el.dataset.slug;
    const files = [...el.files];
    const items = [];
    for (const file of files) items.push({ file, n: await detectChapter(file) });
    items.sort((a, b) => (a.n || 0) - (b.n || 0));
    S.imports[slug] = items;
    paint();
  },
  "epub-pick": (el) => { S.epubFile = el.files[0] || null; },
  "bible-text": (el) => { S.bibleText = el.checked; applyFilters(); },
  "import-process": (el) => store.set("importProcess", el.checked),
  "import-n": (el) => {
    const it = (S.imports[el.dataset.slug] || [])[Number(el.dataset.i)];
    if (it) it.n = Number(el.value) || null;
  },
};

// The actions that read nothing a fetch could change, so a page that is shown from before a change allows them
const LOCAL = new Set(["play", "pl-skip", "pl-close", "dlg-close", "log-close", "sel-none", "filter", "ch-tab", "spk",
  "expand", "bible-imp", "bible-style", "bible-text", "bible-art", "names-all", "names-forget", "pron-edit",
  "pron-cancel", "import-clear", "job-log", "history-all", "goto-log", "part", "ch-jump", "finished", "zoom",
  "zoom-close", "zoom-step"]);

document.addEventListener("click", async (e) => {
  const el = e.target.closest("[data-act]");
  if (!el || el.disabled) return;
  const fn = ACT[el.dataset.act];
  if (!fn) return;
  // a link that is opened in a new tab on purpose stays a link
  if (el.tagName === "A" && (e.ctrlKey || e.metaKey || e.shiftKey)) return;
  e.preventDefault();
  if (S.stale.has(routeKey(S.route)) && $("#view").contains(el) && !LOCAL.has(el.dataset.act)) {
    toast("This page is being fetched again. Try in a moment.");
    return;
  }
  try {
    await fn(el, e);
  } catch (err) {
    toast(err.message, true);
  }
  owedNow();
});

document.addEventListener("change", async (e) => {
  const el = e.target.closest("[data-change]");
  if (!el) return;
  try {
    await CHANGE[el.dataset.change](el, e);
  } catch (err) {
    toast(err.message, true);
  }
});

document.addEventListener("input", (e) => {
  if (e.target.dataset.input === "bible-q") {
    S.bibleQ = e.target.value;
    applyFilters();
  }
  if (e.target.dataset.input === "pron") {
    const key = e.target.closest("[data-pron-row]").dataset.term;
    (S.pronDraft[key] ||= {})[e.target.dataset.pron] = e.target.value;
  }
});

// A press in the view holds the paints nobody asked for, and the one that is owed comes a moment after it ends.
document.addEventListener("pointerdown", (e) => {
  if ($("#view").contains(e.target)) HOLD.down = Date.now();
}, true);

// What was asked for on the page is done, so a paint that waited for the press comes now.
function owedNow() {
  HOLD.until = 0;
  if (HOLD.owed && !HOLD.down && !DRAG.ids) paint(true);
}

function pressEnded() {
  if (!HOLD.down) return;
  HOLD.down = 0;
  HOLD.until = Date.now() + HOLD_AFTER;
  clearTimeout(HOLD.timer);
  HOLD.timer = setTimeout(() => {
    if (HOLD.owed && !DRAG.ids) paint(true);
  }, HOLD_AFTER + 20);
}

document.addEventListener("pointerup", pressEnded, true);
document.addEventListener("pointercancel", pressEnded, true);
document.addEventListener("selectionchange", () => { HOLD.selected = Date.now(); });

// A details that opens gets its body before it shows, on the press and, for any other way of opening, on the event.
document.addEventListener("click", (e) => {
  const summary = e.target.closest ? e.target.closest("summary") : null;
  const d = summary && summary.parentElement;
  if (d && d.dataset.key && !d.open && $("#view").contains(d)) buildBody(d);
}, true);

document.addEventListener("toggle", (e) => {
  const d = e.target;
  if (!d.dataset || !d.dataset.key || !d.isConnected || !$("#view").contains(d)) return;
  if (d.open) {
    OPEN.add(d.dataset.key);
    buildBody(d);
  } else {
    OPEN.delete(d.dataset.key);
  }
}, true);

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) poll();
  schedulePoll();
});

// Dragging queued jobs

const DRAG = { ids: null, late: "0", before: undefined, y: 0, from: 0, moved: false, line: null, frame: 0 };
const DRAG_EDGE = 70;
const DRAG_SCROLL = 14;
// a press that moves less than this many pixels is a tap, which moves nothing
const DRAG_SLOP = 6;

// Puts the drop line where the dragged jobs would land: ahead of the first row whose middle is under the pointer.
function dragOver() {
  const rows = $$("#queue .job.queued").filter((r) => !DRAG.ids.includes(r.dataset.id) && r.dataset.late === DRAG.late);
  if (!rows.length) return;
  const next = rows.find((r) => {
    const box = r.getBoundingClientRect();
    return DRAG.y < box.top + box.height / 2;
  });
  DRAG.before = next ? next.dataset.id : null;
  if (next) next.before(DRAG.line);
  else rows[rows.length - 1].after(DRAG.line);
}

function dragScroll() {
  if (!DRAG.ids) return;
  const low = innerHeight - (document.body.classList.contains("playing") ? 110 : 0);
  const by = DRAG.y < DRAG_EDGE ? -DRAG_SCROLL : DRAG.y > low - DRAG_EDGE ? DRAG_SCROLL : 0;
  if (by && DRAG.moved) {
    scrollBy(0, by);
    dragOver();
  }
  DRAG.frame = requestAnimationFrame(dragScroll);
}

function dragEnd() {
  cancelAnimationFrame(DRAG.frame);
  DRAG.line?.remove();
  $$("#queue .job.moving").forEach((r) => r.classList.remove("moving"));
  document.body.classList.remove("dragging");
  const { ids, before, moved } = DRAG;
  Object.assign(DRAG, { ids: null, before: undefined, line: null, moved: false });
  return { ids, before: moved ? before : undefined };
}

document.addEventListener("pointerdown", (e) => {
  const grip = e.target.closest("[data-grip]");
  if (!grip || e.button > 0 || DRAG.ids) return;
  e.preventDefault();
  const row = grip.closest(".job");
  // a selected job takes the other selected jobs of its half of the queue with it
  const mine = $$("#queue .job.queued").filter((r) => r.dataset.late === row.dataset.late
    && (r === row || (S.qsel.has(row.dataset.id) && S.qsel.has(r.dataset.id))));
  Object.assign(DRAG, { ids: mine.map((r) => r.dataset.id), late: row.dataset.late, before: undefined, y: e.clientY,
    from: e.clientY, moved: false });
  DRAG.line = document.createElement("div");
  DRAG.line.className = "drop-line";
  mine.forEach((r) => r.classList.add("moving"));
  document.body.classList.add("dragging");
  grip.setPointerCapture(e.pointerId);
  dragOver();
  DRAG.frame = requestAnimationFrame(dragScroll);
});

document.addEventListener("pointermove", (e) => {
  if (!DRAG.ids) return;
  DRAG.y = e.clientY;
  if (Math.abs(DRAG.y - DRAG.from) > DRAG_SLOP) DRAG.moved = true;
  dragOver();
});

document.addEventListener("pointerup", async () => {
  if (!DRAG.ids) return;
  const { ids, before } = dragEnd();
  try {
    if (before !== undefined) await post("/api/queue/order", before ? { ids, to: "before", before } : { ids, to: "bottom" });
  } catch (err) {
    toast(err.message, true);
  }
  await poll();
  owedNow();
});

document.addEventListener("pointercancel", () => {
  if (!DRAG.ids) return;
  dragEnd();
  paint();
});

document.addEventListener("keydown", (e) => {
  if ($("#zoomdlg").open && (e.key === "ArrowLeft" || e.key === "ArrowRight")) zoomStep(e.key === "ArrowLeft" ? -1 : 1);
  if (e.key !== "Escape" || !DRAG.ids) return;
  dragEnd();
  paint();
});

$("#logdlg").addEventListener("close", () => { L.id = null; clearTimeout(L.timer); });
// a press beside the image closes it
$("#zoomdlg").addEventListener("click", (e) => { if (e.target.id === "zoomdlg" || e.target.classList.contains("zoom-body")) e.currentTarget.close(); });

// Start

initPlayer();
window.addEventListener("hashchange", () => show());
show();
poll().then(schedulePoll);
