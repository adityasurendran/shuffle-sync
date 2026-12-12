/* Shuffle Sync — client */

const $ = (id) => document.getElementById(id);

const state = {
  device: null,
  devices: [],
  settings: { quality: "192", group_by: "", volume_gain: 0 },
  library: [],
  results: [],
  kind: "songs",
  collection: null,
  crate: [],
  busy: false,
  jobId: null,
  query: "",
  libFilter: "",
};

const els = {
  deviceSlot: $("deviceSlot"),
  rebuildBtn: $("rebuildBtn"),
  ejectBtn: $("ejectBtn"),
  searchForm: $("searchForm"),
  searchInput: $("searchInput"),
  tabs: $("tabs"),
  results: $("results"),
  searchHint: $("searchHint"),
  crateList: $("crateList"),
  crateCount: $("crateCount"),
  crateNote: $("crateNote"),
  playlistName: $("playlistName"),
  quality: $("quality"),
  goBtn: $("goBtn"),
  cancelBtn: $("cancelBtn"),
  libList: $("libList"),
  libCount: $("libCount"),
  libFilter: $("libFilter"),
  storage: $("storage"),
  groupBy: $("groupBy"),
  wipeBtn: $("wipeBtn"),
  overlay: $("overlay"),
  overlayClose: $("overlayClose"),
  pathForm: $("pathForm"),
  pathInput: $("pathInput"),
  rescanBtn: $("rescanBtn"),
  toasts: $("toasts"),
};

/* ------------------------------------------------------------------ utils */

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => (
  { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
));

const ICON = {
  note: '<svg viewBox="0 0 24 24"><path d="M9 18V6l10-2v12" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/><circle cx="6.5" cy="18" r="2.5" fill="none" stroke="currentColor" stroke-width="1.7"/><circle cx="16.5" cy="16" r="2.5" fill="none" stroke="currentColor" stroke-width="1.7"/></svg>',
  plus: '<svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
  check: '<svg viewBox="0 0 24 24"><path d="m5 13 4.5 4.5L19 7" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  x: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"/></svg>',
  trash: '<svg viewBox="0 0 24 24"><path d="M4 7h16M9 7V5h6v2M7 7l1 13h8l1-13" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  search: '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="m16 16 4 4" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>',
  album: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="12" cy="12" r="2" fill="currentColor"/></svg>',
  list: '<svg viewBox="0 0 24 24"><path d="M4 7h16M4 12h16M4 17h10" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
};

function fmtDur(sec) {
  sec = Math.round(sec || 0);
  if (!sec) return "–";
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = String(sec % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
}

function fmtBytes(n) {
  n = Number(n) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

function fmtSpeed(bps) {
  if (!bps) return "";
  return bps > 1024 ** 2 ? `${(bps / 1024 ** 2).toFixed(1)} MB/s` : `${Math.round(bps / 1024)} KB/s`;
}

function toast(message, kind = "") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  els.toasts.append(el);
  setTimeout(() => {
    el.style.transition = "opacity .25s, transform .25s";
    el.style.opacity = "0";
    el.style.transform = "translateY(4px)";
    setTimeout(() => el.remove(), 260);
  }, kind === "err" ? 7000 : 4200);
}

async function api(path, body, method = body === undefined ? "GET" : "POST") {
  const res = await fetch(path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const data = await res.json();
      if (data.detail) detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch { /* ignore */ }
    const err = new Error(detail);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

/* ------------------------------------------------------------------ state */

async function refreshState() {
  const payload = await api("/api/state");
  state.device = payload.device;
  state.devices = payload.devices || [];
  state.settings = payload.settings;
  state.library = payload.library.tracks || [];
  state.libSummary = payload.library;
  applySettings();
  renderAll();
}

function applySettings() {
  els.quality.value = state.settings.quality || "192";
  els.groupBy.value = state.settings.group_by || "";
}

/* Watches the drive so a replug / drive-letter change is picked up without a
   manual refresh (the Shuffle occasionally re-enumerates on Windows). */
function startDeviceWatch() {
  setInterval(async () => {
    if (state.busy || document.hidden) return;
    let payload;
    try {
      payload = await api("/api/device");
    } catch {
      return;
    }
    const before = state.device?.path || null;
    const after = payload.device?.path || null;
    if (before !== after) {
      try {
        await refreshState();
      } catch {
        return;
      }
      if (after) toast("iPod connected", "ok");
      else if (before) toast("iPod disconnected — check the cable", "err");
    } else if (payload.device) {
      state.device = payload.device;
      renderDevice();
      renderStorage();
    }
  }, 6000);
}

function renderAll() {
  renderDevice();
  renderStorage();
  renderLibrary();
  renderCrate();
  if (state.device) els.overlay.hidden = true;
  els.wipeBtn.disabled = !state.device;
}

function showOverlay(show) {
  els.overlay.hidden = !show;
  if (show) setTimeout(() => els.pathInput.focus(), 40);
}

/* ------------------------------------------------------------------ device */

function renderDevice() {
  const d = state.device;
  els.deviceSlot.innerHTML = "";
  const chip = document.createElement("div");
  chip.className = "device-chip" + (d ? "" : " offline");

  if (!d) {
    chip.innerHTML = `<span class="dot"></span><span class="name">No iPod connected</span>`;
    els.deviceSlot.append(chip);
    return;
  }

  const pct = d.total ? Math.min(100, (d.used / d.total) * 100) : 0;
  const name = d.label ? d.label : "iPod";
  chip.innerHTML = `
    <span class="dot"></span>
    <span class="name">${esc(name)}${d.letter ? ` <span style="color:var(--faint);font-family:var(--mono);font-size:11px">${esc(d.letter)}</span>` : ""}</span>
    <span class="bar"><i style="width:${pct.toFixed(1)}%"></i></span>
    <span class="meta">${fmtBytes(d.free)} free</span>`;
  els.deviceSlot.append(chip);
}

function renderStorage() {
  const d = state.device;
  if (!d || !d.total) {
    els.storage.innerHTML = `<div class="storage-legend"><span>No device</span></div>`;
    return;
  }
  const music = d.music_bytes || 0;
  const other = Math.max(0, (d.used || 0) - music);
  const musicPct = (music / d.total) * 100;
  const otherPct = (other / d.total) * 100;
  els.storage.innerHTML = `
    <div class="storage-bar">
      <div class="used" style="width:${musicPct.toFixed(2)}%"></div>
      <div class="other" style="width:${otherPct.toFixed(2)}%"></div>
    </div>
    <div class="storage-legend">
      <span><b>${fmtBytes(music)}</b> music · ${d.track_count} songs</span>
      <span>of ${fmtBytes(d.total)}</span>
    </div>`;
}

/* ------------------------------------------------------------------ crate */

function addToCrate(item) {
  if (!item || !item.id) {
    toast("That item has no playable song id", "err");
    return;
  }
  const existing = state.crate.find((c) => c.id === item.id);
  if (existing) {
    toast(`“${existing.title}” is already in the list`);
    return;
  }
  state.crate.push({
    id: item.id,
    title: item.title || "Unknown",
    artist: item.artist || "",
    album: item.album || "",
    duration: item.duration || 0,
    thumb: item.thumb || "",
    status: "idle",
    percent: 0,
    error: "",
    jobIndex: null,
  });
  renderCrate();
  renderResults();
}

function removeFromCrate(idx) {
  if (state.busy) return;
  state.crate.splice(idx, 1);
  renderCrate();
  renderResults();
}

function crateStatusLabel(item) {
  switch (item.status) {
    case "starting": return `<span class="spin"></span>`;
    case "downloading": return `<span class="status">${Math.round(item.percent)}%</span>`;
    case "processing": return `<span class="status">converting</span>`;
    case "saving": return `<span class="status">saving</span>`;
    case "done": return `<span class="status ok"><span class="check">${ICON.check}</span></span>`;
    case "skipped": return `<span class="status ok">on iPod</span>`;
    case "error": return `<span class="status err">failed</span>`;
    default: return "";
  }
}

function renderCrate() {
  const list = els.crateList;
  list.innerHTML = "";

  els.crateCount.textContent = state.crate.length;
  els.crateCount.classList.toggle("zero", state.crate.length === 0);

  if (!state.crate.length) {
    list.innerHTML = `<div class="empty">
      <svg viewBox="0 0 24 24"><path d="M4 7h16M4 12h10M4 17h13" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
      <div><strong>Nothing queued</strong><p>Search on the left, then hit <b>+</b> to line songs up here.</p></div>
    </div>`;
  }

  state.crate.forEach((item, idx) => {
    const row = document.createElement("div");
    row.className = "crate-item";
    const sub = [item.artist, item.album].filter(Boolean).join(" · ");
    row.innerHTML = `
      <div class="crate-num">${idx + 1}</div>
      <div class="row-main">
        <div class="row-title">${esc(item.title)}</div>
        <div class="row-sub">${esc(sub || " ")}</div>
        ${item.error ? `<div class="item-error" title="${esc(item.error)}">${esc(item.error)}</div>` : ""}
      </div>
      ${crateStatusLabel(item)}
      <button class="icon-btn danger" title="Remove" data-remove="${idx}">${ICON.x}</button>
      ${item.status === "downloading" ? `<div class="progress"><i style="width:${item.percent}%"></i></div>` : ""}
    `;
    list.append(row);
  });

  list.querySelectorAll("[data-remove]").forEach((btn) => {
    btn.disabled = state.busy;
    btn.addEventListener("click", () => removeFromCrate(Number(btn.dataset.remove)));
  });

  const waiting = state.crate.filter((c) => c.status === "idle" || c.status === "error");
  const estMB = waiting.reduce((sum, c) => sum + ((c.duration || 180) * Number(els.quality.value) * 1000) / 8, 0) / 1024 ** 2;
  const free = state.device?.free || 0;

  els.goBtn.disabled = state.busy || waiting.length === 0;
  els.goBtn.textContent = waiting.length
    ? `Add ${waiting.length} song${waiting.length === 1 ? "" : "s"} to iPod`
    : "Add to iPod";

  if (!state.crate.length) {
    els.crateNote.textContent = "";
    els.crateNote.classList.remove("warn");
  } else if (!state.device) {
    els.crateNote.textContent = "Connect the Shuffle, then add these";
    els.crateNote.classList.add("warn");
  } else if (estMB > 0) {
    const tooBig = free && estMB * 1024 ** 2 > free;
    els.crateNote.textContent = `about ${fmtBytes(estMB * 1024 ** 2)}${free ? ` · ${fmtBytes(free)} free` : ""}`;
    els.crateNote.classList.toggle("warn", !!tooBig);
  }
}

/* ------------------------------------------------------------------ search */

function renderSkeletons() {
  els.results.innerHTML = Array.from({ length: 6 }).map(() => `
    <div class="skeleton"><div class="sq"></div><div class="lines"><div class="l1"></div><div class="l2"></div></div></div>
  `).join("");
}

function thumbHTML(item, cls = "thumb") {
  if (item.thumb) {
    return `<img class="${cls}" src="${esc(item.thumb)}" alt="" loading="lazy" referrerpolicy="no-referrer"
      onerror="this.style.visibility='hidden'">`;
  }
  return `<div class="${cls} fallback">${ICON.note}</div>`;
}

function renderResults() {
  const box = els.results;
  box.innerHTML = "";

  if (state.collection) {
    box.append(collectionCard(state.collection));
    return;
  }

  if (!state.results.length) {
    box.innerHTML = `<div class="empty">
      <svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="m16 16 4 4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
      <div><strong>Search YouTube Music</strong>
      <p>Type a song or artist, or paste a YouTube Music link. Albums and playlists work too.</p></div>
    </div>`;
    return;
  }

  state.results.forEach((item) => {
    const row = document.createElement("div");
    row.className = "row";

    if (state.kind === "songs") {
      const added = state.crate.some((c) => c.id === item.id);
      const onIpod = state.library.some((t) => t.videoId && t.videoId === item.id);
      const sub = [item.artist, item.album].filter(Boolean).join(" · ");
      row.innerHTML = `
        ${thumbHTML(item)}
        <div class="row-main">
          <div class="row-title">${esc(item.title)}</div>
          <div class="row-sub">${esc(sub)}${onIpod ? '<span class="tag">on iPod</span>' : ""}</div>
        </div>
        <div class="row-dur">${fmtDur(item.duration)}</div>
        <button class="add-btn ${added ? "added" : ""}" title="${added ? "Already in list" : "Add to list"}">
          ${added ? ICON.check : ICON.plus}
        </button>`;
      row.querySelector(".add-btn").addEventListener("click", () => addToCrate(item));
    } else {
      const meta = item.type === "album"
        ? [item.artist, item.meta].filter(Boolean).join(" · ")
        : [item.artist, item.count ? `${item.count} songs` : ""].filter(Boolean).join(" · ");
      row.innerHTML = `
        ${thumbHTML(item, "thumb")}
        <div class="row-main">
          <div class="row-title">${esc(item.title)}</div>
          <div class="row-sub">${esc(meta)}</div>
        </div>
        <button class="add-btn" title="Open">
          <svg viewBox="0 0 24 24"><path d="m9 6 7 6-7 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
        </button>`;
      row.addEventListener("click", () => openCollection(item));
    }
    box.append(row);
  });
}

function collectionCard(col) {
  const card = document.createElement("div");
  card.className = "collection";
  const preview = col.items.slice(0, 6).map((t) => `
    <div class="row">
      <div class="row-main">
        <div class="row-title">${esc(t.title)}</div>
      </div>
      <div class="row-dur">${fmtDur(t.duration)}</div>
    </div>`).join("");

  card.innerHTML = `
    <div class="collection-head">
      ${thumbHTML(col, "thumb")}
      <div class="row-main">
        <div class="row-title">${esc(col.title)}</div>
        <div class="row-sub">${esc(col.subtitle || "")}${col.items.length ? ` · ${col.items.length} songs` : ""}</div>
      </div>
    </div>
    <div class="collection-tracks">${preview}${col.items.length > 6 ? `<div class="row"><div class="row-main"><div class="row-sub">…and ${col.items.length - 6} more</div></div></div>` : ""}</div>
    <div class="collection-actions">
      <button class="btn primary sm" id="addAll">Add all ${col.items.length}</button>
      <button class="btn ghost sm" id="backToResults">Back</button>
    </div>`;

  card.querySelector("#addAll").addEventListener("click", () => {
    let added = 0;
    col.items.forEach((t) => {
      if (!state.crate.some((c) => c.id === t.id)) {
        state.crate.push({
          id: t.id, title: t.title || "Unknown", artist: t.artist || "",
          album: t.album || "", duration: t.duration || 0, thumb: t.thumb || "",
          status: "idle", percent: 0, error: "", jobIndex: null,
        });
        added += 1;
      }
    });
    state.collection = null;
    renderCrate();
    renderResults();
    toast(`Added ${added} song${added === 1 ? "" : "s"} to the list`, "ok");
  });
  card.querySelector("#backToResults").addEventListener("click", () => {
    state.collection = null;
    renderResults();
  });
  return card;
}

async function doSearch(query) {
  query = query.trim();
  if (!query) return;

  state.collection = null;
  els.searchHint.textContent = "searching…";
  renderSkeletons();

  try {
    const payload = await api("/api/search", { q: query, kind: state.kind, limit: 25 });
    state.results = payload.items || [];
    state.query = query;
    els.searchHint.textContent = payload.source === "youtube" ? "via YouTube" : "YouTube Music";
    renderResults();
    if (!state.results.length) {
      els.results.innerHTML = `<div class="empty"><div><strong>No matches</strong><p>Try different words, or paste a direct link.</p></div></div>`;
    }
  } catch (err) {
    els.searchHint.textContent = "error";
    els.results.innerHTML = `<div class="empty"><div><strong>Search failed</strong><p>${esc(err.message)}</p></div></div>`;
  }
}

async function openCollection(item) {
  els.searchHint.textContent = "opening…";
  renderSkeletons();
  try {
    const payload = await api("/api/resolve", { url: item.browseId });
    if (payload.kind === "song") {
      addToCrate(payload.items[0]);
      await doSearch(state.query);
      return;
    }
    state.collection = payload;
    els.searchHint.textContent = "YouTube Music";
    renderResults();
  } catch (err) {
    els.searchHint.textContent = "error";
    toast(err.message, "err");
    renderResults();
  }
}

async function handlePastedLink(text) {
  if (!/^(https?:\/\/|www\.)|youtu\.?be/.test(text)) return false;
  els.searchHint.textContent = "reading link…";
  renderSkeletons();
  try {
    const payload = await api("/api/resolve", { url: text });
    if (payload.kind === "song") {
      addToCrate(payload.items[0]);
      els.searchHint.textContent = "YouTube Music";
      state.results = payload.items;
      state.kind = "songs";
      syncTabs();
      renderResults();
    } else {
      state.collection = payload;
      els.searchHint.textContent = "YouTube Music";
      renderResults();
    }
  } catch (err) {
    els.searchHint.textContent = "error";
    toast(err.message, "err");
    renderResults();
  }
  return true;
}

/* ------------------------------------------------------------------ library */

function renderLibrary() {
  const list = els.libList;
  const tracks = state.library;
  const filter = state.libFilter.toLowerCase();

  const shown = filter
    ? tracks.filter((t) => `${t.title} ${t.artist} ${t.album}`.toLowerCase().includes(filter))
    : tracks;

  els.libCount.textContent = `${tracks.length} song${tracks.length === 1 ? "" : "s"} · ${fmtBytes(state.libSummary.bytes || 0)}`;

  if (!state.device) {
    list.innerHTML = `<div class="empty">
      <svg viewBox="0 0 24 24"><rect x="4" y="3" width="16" height="18" rx="3" fill="none" stroke="currentColor" stroke-width="1.5"/><circle cx="12" cy="12" r="3" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>
      <div><strong>No iPod connected</strong><p>Plug in the Shuffle with its cable — it appears as a drive called <b>IPOD</b>.</p></div>
      <button class="btn ghost sm" id="connectBtn">Connect an iPod</button>
    </div>`;
    list.querySelector("#connectBtn").addEventListener("click", () => showOverlay(true));
    return;
  }

  if (!tracks.length) {
    list.innerHTML = `<div class="empty">
      <svg viewBox="0 0 24 24"><rect x="4" y="3" width="16" height="18" rx="3" fill="none" stroke="currentColor" stroke-width="1.5"/><circle cx="12" cy="12" r="3" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>
      <div><strong>The iPod is empty</strong><p>Queue some songs and hit <b>Add to iPod</b>.</p></div>
    </div>`;
    return;
  }

  if (!shown.length) {
    list.innerHTML = `<div class="empty"><div><strong>No matches</strong><p>Nothing on the iPod matches “${esc(state.libFilter)}”.</p></div></div>`;
    return;
  }

  list.innerHTML = "";
  shown.forEach((t) => {
    const row = document.createElement("div");
    row.className = "lib-row";
    const sub = [t.artist, t.album].filter(Boolean).join(" · ");
    row.innerHTML = `
      <div class="idx">${tracks.indexOf(t) + 1}</div>
      <div class="row-main">
        <div class="row-title">${esc(t.title)}</div>
        <div class="row-sub">${esc(sub || " ")}</div>
      </div>
      <div class="row-dur">${fmtDur(t.duration)}</div>
      <button class="icon-btn danger" title="Remove from iPod">${ICON.trash}</button>`;
    row.querySelector("button").addEventListener("click", () => deleteTrack(t));
    list.append(row);
  });
}

async function deleteTrack(track) {
  if (!state.device) return;
  if (state.busy) return toast("Wait for the current transfer to finish", "err");
  try {
    const payload = await api("/api/library/track", { rel: track.rel });
    state.library = payload.tracks;
    state.device = payload.device;
    Object.assign(state.libSummary, payload);
    toast(`Removed “${track.title}”`, "ok");
    renderDevice();
    renderStorage();
    renderLibrary();
  } catch (err) {
    toast(err.message, "err");
  }
}

async function refreshLibrary() {
  try {
    const payload = await api("/api/library");
    state.device = payload.device;
    state.library = payload.tracks;
    state.libSummary = payload;
    renderDevice();
    renderStorage();
    renderLibrary();
  } catch (err) {
    toast(err.message, "err");
  }
}

/* ------------------------------------------------------------------ download */

function setBusy(busy) {
  state.busy = busy;
  els.goBtn.hidden = busy;
  els.cancelBtn.hidden = !busy;
  els.cancelBtn.disabled = false;
  els.cancelBtn.textContent = "Stop";
  els.rebuildBtn.disabled = busy;
  els.crateList.querySelectorAll("button").forEach((b) => { b.disabled = busy; });
  renderCrate();
}

async function startDownload() {
  if (state.busy) return;
  if (!state.device) {
    showOverlay(true);
    toast("Connect the Shuffle first", "err");
    return;
  }
  const items = state.crate.filter((c) => c.status === "idle" || c.status === "error");
  if (!items.length) return;

  items.forEach((item, i) => {
    item.status = "starting";
    item.percent = 0;
    item.error = "";
    item.jobIndex = i;
  });
  renderCrate();
  setBusy(true);

  try {
    const payload = await api("/api/download", {
      items: items.map((i) => ({
        id: i.id, title: i.title, artist: i.artist, album: i.album,
        duration: i.duration, thumb: i.thumb,
      })),
      playlist: els.playlistName.value,
    });
    state.jobId = payload.job;
    listen(payload.job);
  } catch (err) {
    setBusy(false);
    items.forEach((i) => { i.status = "error"; i.error = err.message; });
    renderCrate();
    toast(err.message, "err");
  }
}

function listen(jobId) {
  const source = new EventSource(`/api/jobs/${jobId}/stream`);

  source.onmessage = (msg) => {
    let ev;
    try { ev = JSON.parse(msg.data); } catch { return; }
    handleEvent(ev, source);
  };

  source.onerror = () => {
    // stream ended or hiccuped; fall back to a snapshot read
    source.close();
    if (!state.busy) return;
    pollJob(jobId);
  };
}

async function pollJob(jobId) {
  for (let attempt = 0; attempt < 600; attempt++) {
    await new Promise((r) => setTimeout(r, 1000));
    try {
      const snap = await api(`/api/jobs/${jobId}`);
      snapshotApply(snap.events || []);
      if (snap.state === "done") return;
    } catch {
      return;
    }
  }
}

function snapshotApply(events) {
  events.forEach((ev) => {
    if (ev.type !== "finished") handleEvent(ev, null);
  });
  const fin = events.find((e) => e.type === "finished");
  if (fin) handleEvent(fin, null);
}

function handleEvent(ev, source) {
  const crateItem = ev.index !== undefined
    ? state.crate.find((c) => c.jobIndex === ev.index)
    : null;

  switch (ev.type) {
    case "job":
      els.crateNote.textContent = "starting…";
      break;

    case "item": {
      if (!crateItem) break;
      if (ev.state === "starting") {
        crateItem.status = "starting";
      } else if (ev.state === "downloading") {
        crateItem.status = "downloading";
        crateItem.percent = ev.percent || 0;
        const bits = [fmtSpeed(ev.speed), ev.eta ? `${ev.eta}s left` : ""].filter(Boolean);
        els.crateNote.textContent = bits.join(" · ");
      } else if (ev.state === "processing") {
        crateItem.status = "processing";
        crateItem.percent = 100;
        els.crateNote.textContent = "converting to MP3…";
      } else if (ev.state === "done") {
        crateItem.status = "done";
        crateItem.percent = 100;
        crateItem.rel = ev.rel;
      } else if (ev.state === "skipped") {
        crateItem.status = "skipped";
      } else if (ev.state === "error") {
        crateItem.status = "error";
        crateItem.error = ev.error || "failed";
      } else if (ev.state === "cancelled") {
        crateItem.status = "error";
        crateItem.error = "cancelled";
      }
      renderCrate();
      break;
    }

    case "status":
      els.crateNote.textContent = ev.message;
      break;

    case "warning":
      toast(ev.message, "err");
      break;

    case "library":
      refreshLibrary();
      break;

    case "finished": {
      if (source) source.close();
      setBusy(false);
      state.jobId = null;
      const s = ev.stats || {};
      state.crate = state.crate.filter((c) => c.status === "error" && c.error !== "cancelled");
      state.crate.forEach((c) => { c.jobIndex = null; });
      renderCrate();
      refreshLibrary().then(() => { renderCrate(); renderResults(); });

      if (ev.cancelled) {
        toast("Stopped");
      } else if (s.ok) {
        toast(`Added ${s.ok} song${s.ok === 1 ? "" : "s"} to the iPod`, "ok");
      } else if (s.failed) {
        toast(`${s.failed} song${s.failed === 1 ? "" : "s"} failed`, "err");
      } else if (s.skipped) {
        toast("Those songs are already on the iPod");
      }
      els.crateNote.textContent = "";
      els.playlistName.value = "";
      break;
    }
  }
}

async function cancelDownload() {
  if (!state.jobId) return;
  els.cancelBtn.disabled = true;
  try {
    await api(`/api/jobs/${state.jobId}/cancel`, {});
    els.cancelBtn.textContent = "Stopping…";
  } catch (err) {
    toast(err.message, "err");
  }
}

/* ------------------------------------------------------------------ device ops */

async function rebuild() {
  if (!state.device) return;
  els.rebuildBtn.disabled = true;
  try {
    const payload = await api("/api/library/rebuild", {});
    state.library = payload.tracks;
    state.device = payload.device;
    state.libSummary = payload;
    renderDevice();
    renderStorage();
    renderLibrary();
    const s = payload.summary;
    toast(`Index rebuilt: ${s.tracks} songs, ${s.playlists} playlist${s.playlists === 1 ? "" : "s"}`, "ok");
  } catch (err) {
    toast(err.message, "err");
  } finally {
    els.rebuildBtn.disabled = false;
  }
}

async function eject() {
  if (!state.device) return;
  try {
    await api("/api/device/eject", {});
    toast("Ejected — safe to unplug", "ok");
    setTimeout(refreshState, 1800);
  } catch (err) {
    toast(err.message, "err");
  }
}

async function wipe() {
  if (!state.device) return;
  if (!state.library.length) return toast("The iPod is already empty");
  if (!confirm(`Delete all ${state.library.length} songs from the iPod?`)) return;
  try {
    const payload = await api("/api/library/wipe", { confirm: true });
    state.library = payload.tracks;
    state.device = payload.device;
    state.libSummary = payload;
    renderDevice();
    renderStorage();
    renderLibrary();
    toast(`Removed ${payload.removed} songs`, "ok");
  } catch (err) {
    toast(err.message, "err");
  }
}

async function saveSetting(key, value) {
  try {
    state.settings = await api("/api/settings", { [key]: value });
    toast("Saved", "ok");
    await refreshLibrary();
  } catch (err) {
    toast(err.message, "err");
    applySettings();
  }
}

/* ------------------------------------------------------------------ events */

function syncTabs() {
  els.tabs.querySelectorAll(".tab").forEach((t) => {
    t.classList.toggle("active", t.dataset.kind === state.kind);
  });
}

function bind() {
  els.searchForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = els.searchInput.value.trim();
    if (!text) return;
    if (!(await handlePastedLink(text))) await doSearch(text);
  });

  els.tabs.addEventListener("click", (e) => {
    const tab = e.target.closest(".tab");
    if (!tab) return;
    state.kind = tab.dataset.kind;
    state.collection = null;
    syncTabs();
    if (state.query) doSearch(state.query);
    else renderResults();
  });

  els.goBtn.addEventListener("click", startDownload);
  els.cancelBtn.addEventListener("click", cancelDownload);
  els.rebuildBtn.addEventListener("click", rebuild);
  els.ejectBtn.addEventListener("click", eject);
  els.wipeBtn.addEventListener("click", wipe);

  els.groupBy.addEventListener("change", () => saveSetting("group_by", els.groupBy.value));
  els.quality.addEventListener("change", () => {
    saveSetting("quality", els.quality.value).then(renderCrate);
  });

  els.libFilter.addEventListener("input", () => {
    state.libFilter = els.libFilter.value;
    renderLibrary();
  });

  els.pathForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const path = els.pathInput.value.trim();
    if (!path) return;
    try {
      const payload = await api("/api/select", { path });
      state.device = payload.device;
      state.devices = payload.devices || [];
      state.library = payload.library.tracks || [];
      state.libSummary = payload.library;
      renderAll();
      toast("iPod connected", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  els.rescanBtn.addEventListener("click", async () => {
    await refreshState();
    if (!state.device) toast("Still nothing found — check the cable and that the drive appears", "err");
  });

  els.overlayClose.addEventListener("click", () => showOverlay(false));
  els.overlay.addEventListener("mousedown", (e) => {
    if (e.target === els.overlay) showOverlay(false);
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") showOverlay(false);
    if (e.key === "/" && document.activeElement !== els.searchInput) {
      e.preventDefault();
      els.searchInput.focus();
    }
  });

  // Warn before leaving mid-transfer
  window.addEventListener("beforeunload", (e) => {
    if (state.busy) {
      e.preventDefault();
      e.returnValue = "";
    }
  });
}

/* ------------------------------------------------------------------ boot */

(async function boot() {
  bind();
  syncTabs();
  renderResults();
  renderCrate();
  try {
    await refreshState();
  } catch (err) {
    toast(`Could not reach the backend: ${err.message}`, "err");
  }
  if (!state.device) showOverlay(true);
  startDeviceWatch();
})();
