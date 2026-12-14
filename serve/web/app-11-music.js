// serve/web/app-11-music.js - part of the web app (see app-01-util.js): inbuilt Music tab
// (Deezer -> FLAC downloader, YouTube -> FLAC/MP3 converter, ~/Music library browser & phone sync).
// A classic script, loaded in order by index.html; it shares its globals with the others.
"use strict";

const loadMusicView = (() => {
  let initialized = false;
  let musicStatus = null;
  let curLibPath = "";
  let libSearchTimer = null;

  const mel = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") n.className = v;
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else if (v !== null && v !== undefined && v !== false) n.setAttribute(k, v === true ? "" : String(v));
    }
    for (const kid of kids.flat()) {
      if (kid !== null && kid !== undefined) n.append(kid.nodeType ? kid : String(kid));
    }
    return n;
  };

  const mmss = (s) => `${Math.floor((Number(s) || 0) / 60)}:${String((Number(s) || 0) % 60).padStart(2, "0")}`;
  const yr = (d) => (d ? String(d).slice(0, 4) : "");
  const TYPE_NAMES = { album: "Album", ep: "EP", single: "Single", compile: "Compilation" };
  const isLink = (q) => /^https?:\/\//i.test(String(q || "").trim());
  const fmtBytes = (b) => {
    const n = Number(b) || 0;
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
    return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  };

  async function mapi(path, body) {
    const opts = body === undefined
      ? { headers: headers(false), cache: "no-store" }
      : { method: "POST", headers: headers(true), body: JSON.stringify(body) };
    const r = await fetch(path.replace(/^\//, ""), opts);
    const data = await r.json().catch(() => ({}));
    if (!r.ok) {
      const msg = (data.error && typeof data.error === "object" ? data.error.message : data.error) || `HTTP ${r.status}`;
      throw new Error(msg);
    }
    return data;
  }

  function switchSubTab(name) {
    for (const b of document.querySelectorAll("[data-music-tab]")) {
      b.setAttribute("aria-selected", String(b.dataset.musicTab === name));
    }
    for (const p of ["deezer", "youtube", "library"]) {
      const node = $(`music-panel-${p}`);
      if (node) node.hidden = p !== name;
    }
    if (name === "library") loadLibrary(curLibPath, ($("music-lib-search") || {}).value || "");
  }

  // ---------------------------------------------------------------- status & settings
  function accountBadge(a) {
    if (!a || !a.set) return { text: "No Deezer ARL set", short: "No ARL", cls: "st-badge--queued" };
    if (a.valid === false) return { text: "Deezer ARL invalid or expired", short: "ARL expired", cls: "st-badge--error" };
    if (a.valid === null) return { text: a.error || "Could not check Deezer account", short: "Check failed", cls: "st-badge--queued" };
    const plan = a.offer ? ` (${a.offer})` : "";
    if (a.lossless) return { text: `Deezer: FLAC unlocked ✔${plan}`, short: "FLAC ready", cls: "st-badge--ok" };
    if (a.hq) return { text: `Deezer: MP3 320 only${plan}`, short: "MP3 320 only", cls: "st-badge--queued" };
    return { text: `Deezer: free account (MP3 128)${plan}`, short: "Free plan", cls: "st-badge--queued" };
  }

  function renderMusicStatus(s) {
    musicStatus = s;
    const pill = $("music-account-pill");
    const line = $("music-status-line");
    const accBox = $("music-account-box");
    const toolsGrid = $("music-tools-grid");
    const autoToggle = $("music-autosync-toggle");
    const phoneBadge = $("music-phone-badge");
    const libRoot = $("music-lib-root");
    if (!s) return;

    const a = accountBadge(s.account || {});
    if (pill) { pill.className = `st-badge ${a.cls}`; pill.textContent = a.short; }
    if (line) line.textContent = `${a.text} · ${s.music || "~/Music"}`;
    if (accBox) accBox.replaceChildren(mel("span", { class: `st-badge ${a.cls}` }, a.text));
    if (libRoot && s.music) libRoot.textContent = s.music;
    if (autoToggle) autoToggle.setAttribute("aria-checked", String(Boolean((s.settings || {}).auto_sync_phone !== false)));
    if ($("music-twoway-toggle")) $("music-twoway-toggle").setAttribute("aria-checked", String((s.settings || {}).two_way_auto !== false));
    renderTwoWay(s.two_way);

    if (phoneBadge) {
      const ph = s.phone || {};
      const pend = ph.pending_sync ? ` · ${ph.pending_sync} pending` : "";
      if (ph.syncing) {
        phoneBadge.className = "st-badge st-badge--generating";
        phoneBadge.textContent = `Phone: syncing…${pend}`;
      } else if (ph.connected) {
        phoneBadge.className = "st-badge st-badge--ok";
        phoneBadge.textContent = `Phone online${pend}`;
      } else {
        phoneBadge.className = "st-badge";
        phoneBadge.textContent = `Phone offline${pend}`;
      }
    }

    if (toolsGrid) {
      const row = (name, val, isPath) => {
        if (isPath) {
          return mel("li", { class: "music-tool-item" }, mel("span", {}, name), mel("code", { title: val }, val || "~/Music"));
        }
        const label = val ? (val === true ? "Ready" : val === "uv" ? "Ready (uv)" : String(val)) : "Missing";
        return mel("li", { class: "music-tool-item" },
          mel("span", {}, name),
          mel("span", { class: `st-badge ${val ? "st-badge--ok" : "st-badge--error"}` }, label));
      };
      toolsGrid.replaceChildren(
        row("ffmpeg", s.ffmpeg),
        row("yt-dlp", s.ytdlp),
        row("streamrip", s.streamrip),
        row("Strawberry (PC)", s.strawberry),
        row("Music folder", s.music, true)
      );
    }
  }

  // ---------------------------------------------------------------- two-way phone sync
  let syncMsgFromClick = false;

  function renderTwoWay(tw) {
    if (!tw) return;
    const msgEl = $("music-sync-msg");
    if (msgEl && !syncMsgFromClick) {
      const when = tw.last_at ? new Date(tw.last_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
      msgEl.textContent = tw.running ? "Two-way sync running…"
        : tw.first_sync ? (tw.needs_confirm ? "First two-way sync: check the lists below, then Confirm."
          : "Two-way sync: press Sync now to see what the first sync would do.")
          : when ? `Last sync ${when} · ${tw.message || ""}` : "";
    }
    renderSyncPreview(tw.needs_confirm);
  }

  function renderSyncPreview(p) {
    const box = $("music-sync-preview");
    if (!box) return;
    if (!p) { box.hidden = true; return; }
    const c = p.counts || {};
    const title = p.first_sync
      ? "First two-way sync. Check what it will do, then confirm:"
      : `Deletions are waiting for your OK${p.hold_reason ? ` (${p.hold_reason})` : ""}:`;
    $("music-sync-preview-title").textContent = title;
    const group = (label, items, n) => {
      if (!n) return null;
      const more = n > items.length ? mel("li", { class: "muted" }, `… and ${n - items.length} more`) : null;
      return mel("details", { class: "music-sync-group" },
        mel("summary", {}, `${label} (${n})`),
        mel("ul", {}, ...items.slice(0, 200).map((x) => mel("li", {}, typeof x === "string" ? x
          : `${x.path} — keeps the ${x.winner === "pc" ? "PC" : "phone"} copy (${x.why})`)), more));
    };
    $("music-sync-preview-lists").replaceChildren(...[
      group("Copy to the phone", p.push || [], c.push || 0),
      group("Copy to the PC", p.pull || [], c.pull || 0),
      group("Move to the PC's trash (deleted on the phone)", p.delete_pc || [], c.delete_pc || 0),
      group("Move to the phone's trash (deleted on the PC)", p.delete_phone || [], c.delete_phone || 0),
      group("Different on both sides", p.conflicts || [], c.conflicts || 0),
    ].filter(Boolean));
    box.hidden = false;
  }

  async function runTwoWay(body) {
    const b = $("music-sync-all-btn");
    const msgEl = $("music-sync-msg");
    if (b) b.disabled = true;
    syncMsgFromClick = true;
    if (msgEl) msgEl.textContent = body.confirm ? "Syncing both ways…" : "Comparing the PC and the phone…";
    try {
      const r = await mapi("/api/music/library/sync", { two_way: true, ...body });
      if (msgEl) msgEl.textContent = r.message || "Done";
      renderSyncPreview(r.needs_confirm);
      toast(r.ok ? "success" : "warn", "Phone sync", r.message || "Done");
    } catch (e) {
      if (msgEl) msgEl.textContent = e.message;
      toast("error", "Phone sync", e.message);
    } finally {
      if (b) b.disabled = false;
      syncMsgFromClick = false;
      refreshMusicStatus(false);
    }
  }

  async function refreshMusicStatus(force = false) {
    try {
      const s = await mapi("/api/music/status" + (force ? "?refresh=1" : ""));
      renderMusicStatus(s);
      if (s && s.account && !s.account.set && $("music-settings")) {
        $("music-settings").open = true;
      }
    } catch (e) {
      if ($("music-status-line")) $("music-status-line").textContent = e.message;
    }
  }

  // ---------------------------------------------------------------- download jobs
  async function startMusicJob(body, statusEl, button) {
    if (button) button.disabled = true;
    statusEl.className = "music-status";
    statusEl.replaceChildren(mel("div", { class: "music-status__panel" }, "Starting…"));
    try {
      let job = await mapi("/api/music/jobs", body);
      const cancel = mel("button", { type: "button", class: "st-btn st-btn--secondary st-btn--sm" }, "Cancel");
      cancel.addEventListener("click", () => {
        cancel.disabled = true;
        mapi(`/api/music/jobs/${job.id}/cancel`, {}).catch(() => {});
      });
      while (job.state === "queued" || job.state === "working") {
        const pct = Math.max(0, Math.min(100, Number(job.progress) || 0));
        const bar = mel("div", { class: "st-progress__bar" });
        bar.style.width = `${pct}%`;
        statusEl.replaceChildren(
          mel("div", { class: "music-status__panel" },
            mel("div", { class: "music-status__row" },
              mel("span", {}, mel("span", { class: "music-status__pct" }, `${pct}%`), ` · ${job.message}`),
              cancel),
            mel("div", { class: "st-progress", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": pct }, bar))
        );
        await new Promise((ok) => setTimeout(ok, 1000));
        job = await mapi(`/api/music/jobs/${job.id}`);
      }
      renderJobResult(job, body, statusEl, button);
      refreshMusicStatus(false);
    } catch (e) {
      statusEl.className = "music-status music-status--error";
      statusEl.replaceChildren(mel("div", { class: "music-status__panel" }, e.message));
    } finally {
      if (button) button.disabled = false;
    }
  }

  function renderJobResult(job, body, statusEl, button) {
    if (job.state === "done") {
      const openBtn = mel("button", { type: "button", class: "st-btn st-btn--secondary st-btn--sm android-hide" }, "Open folder");
      openBtn.addEventListener("click", () => mapi(`/api/music/jobs/${job.id}/open`, {}).catch((e) => toast("error", "Open folder", e.message)));
      const isAlbum = job.kind === "album";
      const head = isAlbum
        ? (job.message.startsWith("Already") ? `✔ ${job.message}` : `✔ ${job.message} · ${job.source}`)
        : (job.message === "Saved" ? `✔ Saved · ${job.source}` : `✔ ${job.message}`);
      statusEl.className = job.missing ? "music-status music-status--warn" : "music-status music-status--ok";
      const kids = [
        mel("div", { class: "music-status__row" }, mel("span", {}, head)),
        mel("div", { class: "music-status__path" }, mel("code", {}, job.savedTo || ""), openBtn),
      ];
      if (job.missing) {
        const ytBtn = mel("button", { type: "button", class: "st-btn st-btn--secondary st-btn--sm" }, `Get the ${job.missing} missing from YouTube (not the original)`);
        ytBtn.addEventListener("click", () => startMusicJob({ ...body, allowYoutube: true }, statusEl, button));
        kids.push(mel("div", { class: "music-row" }, ytBtn));
      }
      statusEl.replaceChildren(mel("div", { class: "music-status__panel" }, ...kids));
    } else if (job.state === "needs-choice") {
      const ytBtn = mel("button", { type: "button", class: "st-btn st-btn--secondary st-btn--sm" }, "Get it from YouTube instead (not the original)");
      ytBtn.addEventListener("click", () => startMusicJob({ ...body, allowYoutube: true }, statusEl, button));
      statusEl.className = "music-status music-status--warn";
      statusEl.replaceChildren(
        mel("div", { class: "music-status__panel" },
          mel("span", {}, "Original not available: " + job.message),
          mel("div", { class: "music-row" }, ytBtn))
      );
    } else if (job.state === "cancelled") {
      statusEl.className = "music-status";
      statusEl.replaceChildren(mel("div", { class: "music-status__panel" }, "Cancelled."));
    } else {
      statusEl.className = "music-status music-status--error";
      statusEl.replaceChildren(mel("div", { class: "music-status__panel" }, job.message || "Download failed"));
    }
  }

  // ---------------------------------------------------------------- Deezer search & rendering
  const dzFormat = () => ($("music-dz-format") || {}).value || "flac";
  const ytFormat = () => ($("music-yt-format") || {}).value || "flac";
  const dzSay = (text, err = false) => {
    const r = $("music-dz-results");
    if (r) r.replaceChildren(mel("div", { class: `music-note${err ? " music-note--error" : ""}` }, text));
  };

  function trackRow(t) {
    const statusEl = mel("div", { class: "music-status" });
    const btn = mel("button", { type: "button", class: "st-btn st-btn--primary st-btn--sm" }, "Download");
    btn.addEventListener("click", () => startMusicJob({ kind: "deezer", id: t.id, format: dzFormat() }, statusEl, btn));
    return mel("li", { class: "music-item" },
      t.album && t.album.cover_small ? mel("img", { src: t.album.cover_small, alt: "", width: 56, height: 56, loading: "lazy" }) : null,
      mel("div", { class: "music-item__meta" },
        mel("strong", {}, t.title || ""),
        mel("span", { class: "music-item__sub" }, `${(t.artist && t.artist.name) || ""} · ${(t.album && t.album.title) || ""} · ${mmss(t.duration)}`),
        t.preview ? mel("audio", { controls: true, preload: "none", src: t.preview }) : null,
        statusEl),
      mel("div", { class: "music-item__actions" }, btn));
  }

  function albumRow(a, artistName) {
    const statusEl = mel("div", { class: "music-status" });
    const btn = mel("button", { type: "button", class: "st-btn st-btn--primary st-btn--sm" }, "Download album");
    const start = () => startMusicJob({ kind: "album", id: a.id, format: dzFormat() }, statusEl, btn);
    btn.addEventListener("click", start);
    const list = mel("ul", { class: "music-tracks", hidden: true });
    const show = mel("button", { type: "button", class: "st-btn st-btn--secondary st-btn--sm" }, "Show songs");
    show.addEventListener("click", async () => {
      if (!list.hidden) { list.hidden = true; show.textContent = "Show songs"; return; }
      list.hidden = false; show.textContent = "Hide songs";
      if (list.childElementCount) return;
      list.append(mel("li", { class: "muted small" }, "Loading…"));
      try {
        const d = await mapi(`/api/music/deezer/info?type=album&id=${encodeURIComponent(a.id)}&sub=tracks&limit=500`);
        list.replaceChildren(...(d.data || []).map((t) => trackRow({ ...t, album: { title: a.title } })));
      } catch (e) {
        list.replaceChildren(mel("li", { class: "music-note music-note--error" }, e.message));
      }
    });
    const info = [(a.artist && a.artist.name) || artistName, TYPE_NAMES[a.record_type] || "", yr(a.release_date), a.nb_tracks ? `${a.nb_tracks} songs` : ""]
      .filter(Boolean).join(" · ");
    const li = mel("li", { class: "music-item" },
      mel("img", { src: a.cover_medium || a.cover_small || "", alt: "", width: 84, height: 84, loading: "lazy" }),
      mel("div", { class: "music-item__meta" }, mel("strong", {}, a.title || ""), mel("span", { class: "music-item__sub" }, info), statusEl, list),
      mel("div", { class: "music-item__actions" }, btn, show));
    li.start = start;
    return li;
  }

  function artistRow(ar) {
    const btn = mel("button", { type: "button", class: "st-btn st-btn--primary st-btn--sm" }, "Show albums");
    btn.addEventListener("click", () => loadArtist(ar.id, ar.name));
    return mel("li", { class: "music-item" },
      mel("img", { src: ar.picture_medium || ar.picture_small || "", alt: "", width: 84, height: 84, loading: "lazy", class: "round" }),
      mel("div", { class: "music-item__meta" },
        mel("strong", {}, ar.name || ""),
        mel("span", { class: "music-item__sub" }, `${ar.nb_album || 0} releases · ${(ar.nb_fan || 0).toLocaleString()} fans`)),
      mel("div", { class: "music-item__actions" }, btn));
  }

  async function loadArtist(id, name) {
    dzSay("Loading albums…");
    try {
      if (!name) name = (await mapi(`/api/music/deezer/info?type=artist&id=${encodeURIComponent(id)}`)).name;
      const d = await mapi(`/api/music/deezer/info?type=artist&id=${encodeURIComponent(id)}&sub=albums&limit=500`);
      const groups = { album: [], ep: [], single: [], compile: [] };
      for (const a of (d.data || [])) (groups[a.record_type] || groups.album).push(a);
      for (const g of Object.values(groups)) g.sort((x, y) => String(y.release_date || "").localeCompare(String(x.release_date || "")));
      const albumRows = groups.album.map((a) => albumRow(a, name));
      let allBtn = null;
      if (albumRows.length) {
        allBtn = mel("button", { type: "button", class: "st-btn st-btn--primary st-btn--sm" }, `Download all ${albumRows.length} albums`);
        allBtn.addEventListener("click", () => {
          if (!confirm(`Download all ${albumRows.length} albums by ${name}? Already downloaded songs are skipped.`)) return;
          allBtn.disabled = true;
          albumRows.forEach((r) => r.start());
        });
      }
      const head = mel("div", { class: "music-artist-head" },
        mel("div", {}, mel("h2", {}, name), albumRows.length ? mel("p", { class: "muted small" }, "EPs, singles and compilations below are downloaded one by one.") : null),
        allBtn);
      const section = (title, rows) => rows.length
        ? [mel("h3", { class: "music-section-title" }, title, mel("span", { class: "st-badge" }, String(rows.length))), mel("ul", { class: "music-list" }, rows)]
        : [];
      const parts = [
        head,
        ...section("Albums", albumRows),
        ...section("EPs", groups.ep.map((a) => albumRow(a, name))),
        ...section("Singles", groups.single.map((a) => albumRow(a, name))),
        ...section("Compilations", groups.compile.map((a) => albumRow(a, name))),
      ];
      if (!(d.data || []).length) parts.push(mel("div", { class: "music-note" }, "No albums found for this artist."));
      $("music-dz-results").replaceChildren(...parts);
    } catch (e) {
      dzSay(e.message, true);
    }
  }

  async function openDeezerLink(url) {
    dzSay("Reading the link…");
    try {
      const link = await mapi("/api/music/deezer/resolve", { url });
      if (link.type === "artist") return loadArtist(link.id);
      if (link.type === "album") {
        const alb = await mapi(`/api/music/deezer/info?type=album&id=${encodeURIComponent(link.id)}`);
        $("music-dz-results").replaceChildren(mel("ul", { class: "music-list" }, albumRow(alb)));
        return;
      }
      if (link.type === "track") {
        const statusEl = mel("div", { class: "music-status" });
        $("music-dz-results").replaceChildren(
          mel("div", { class: "music-item" },
            mel("div", { class: "music-item__meta" }, mel("strong", {}, "Deezer song link"), mel("span", { class: "music-item__sub" }, url), statusEl))
        );
        return startMusicJob({ kind: "deezer", url, format: dzFormat() }, statusEl);
      }
      dzSay("Playlists aren’t supported. Paste a song, album or artist link.", true);
    } catch (e) {
      dzSay(e.message, true);
    }
  }

  async function runDeezerSearch(q, type) {
    if (isLink(q)) return openDeezerLink(q.trim());
    dzSay("Searching…");
    try {
      const limit = type === "artist" ? 15 : 25;
      const d = await mapi(`/api/music/deezer/search?q=${encodeURIComponent(q)}&type=${encodeURIComponent(type)}&limit=${limit}`);
      const rows = d.data || [];
      if (!rows.length) return dzSay(`No ${type === "album" ? "albums" : type === "artist" ? "artists" : "songs"} found.`);
      const fn = type === "album" ? (a) => albumRow(a) : type === "artist" ? artistRow : trackRow;
      $("music-dz-results").replaceChildren(mel("ul", { class: "music-list" }, rows.map(fn)));
    } catch (e) {
      dzSay(e.message, true);
    }
  }

  // ---------------------------------------------------------------- Local Library (~/Music)
  async function loadLibrary(path = "", q = "") {
    curLibPath = path;
    const listEl = $("music-lib-list");
    const crumbEl = $("music-lib-crumb");
    const upBtn = $("music-lib-up-btn");
    if (!listEl) return;
    if (crumbEl) crumbEl.textContent = path ? `/${path}` : "/";
    if (upBtn) upBtn.hidden = !path;
    listEl.replaceChildren(mel("div", { class: "music-note" }, "Loading library…"));
    try {
      const d = await mapi(`/api/music/library?path=${encodeURIComponent(path)}&q=${encodeURIComponent(q)}`);
      const items = d.items || [];
      if (!items.length) {
        listEl.replaceChildren(mel("div", { class: "music-note" }, q ? `No matches for “${q}”.` : "This folder is empty."));
        return;
      }
      const rows = items.map((it) => {
        const nameEl = it.is_dir
          ? mel("span", { class: "music-lib-row__name music-lib-row__name--dir", onclick: () => loadLibrary(it.path, "") }, `📁 ${it.name}`)
          : mel("span", { class: "music-lib-row__name" }, `🎵 ${it.name}`);
        const subParts = it.is_dir
          ? [`${it.tracks || 0} audio file${it.tracks === 1 ? "" : "s"}`]
          : [fmtBytes(it.size), (it.ext || "").replace(".", "").toUpperCase()];
        if (q && it.path !== it.name) subParts.push(it.path);
        if (it.pending_sync) subParts.push("pending phone sync");

        const playBtn = mel("button", { type: "button", class: "st-btn st-btn--primary st-btn--sm android-hide", title: "Play in Strawberry on PC" }, "Play");
        playBtn.addEventListener("click", async () => {
          playBtn.disabled = true;
          try {
            const r = await mapi("/api/music/library/play", { path: it.path });
            toast("success", "Strawberry", `Loaded ${r.count} file(s)`);
          } catch (e) {
            toast("error", "Strawberry", e.message);
          } finally { playBtn.disabled = false; }
        });

        const syncBtn = mel("button", { type: "button", class: "st-btn st-btn--secondary st-btn--sm", title: "Send to phone (/sdcard/Music)" }, "Send to phone");
        syncBtn.addEventListener("click", async () => {
          syncBtn.disabled = true;
          try {
            const r = await mapi("/api/music/library/sync", { path: it.path });
            toast(r.ok ? "success" : "warn", "Phone sync", r.message || "Done");
            refreshMusicStatus(false);
          } catch (e) {
            toast("error", "Phone sync", e.message);
          } finally { syncBtn.disabled = false; }
        });

        const delBtn = mel("button", { type: "button", class: "st-btn st-btn--danger st-btn--sm", title: "Move to ~/Music/.trash" }, "Delete");
        delBtn.addEventListener("click", async () => {
          if (!confirm(`Move “${it.path}” to ~/Music/.trash?`)) return;
          delBtn.disabled = true;
          try {
            await mapi("/api/music/library/delete", { path: it.path });
            toast("info", "Moved to trash", it.name);
            loadLibrary(curLibPath, ($("music-lib-search") || {}).value || "");
          } catch (e) {
            toast("error", "Delete failed", e.message);
            delBtn.disabled = false;
          }
        });

        return mel("div", { class: "music-lib-row" },
          mel("div", { class: "music-lib-row__main" }, nameEl, mel("span", { class: "music-item__sub" }, subParts.filter(Boolean).join(" · "))),
          mel("div", { class: "music-lib-row__btns" }, playBtn, syncBtn, delBtn));
      });
      listEl.replaceChildren(...rows);
    } catch (e) {
      listEl.replaceChildren(mel("div", { class: "music-note music-note--error" }, e.message));
    }
  }

  // ---------------------------------------------------------------- init wiring
  function initOnce() {
    if (initialized) return;
    initialized = true;

    for (const b of document.querySelectorAll("[data-music-tab]")) {
      b.addEventListener("click", () => switchSubTab(b.dataset.musicTab));
    }

    const dzForm = $("music-deezer-form");
    if (dzForm) {
      dzForm.addEventListener("submit", (e) => {
        e.preventDefault();
        const q = ($("music-dz-q").value || "").trim();
        const type = ($("music-dz-type").value || "track");
        if (q) runDeezerSearch(q, type);
      });
    }

    const ytForm = $("music-yt-form");
    if (ytForm) {
      ytForm.addEventListener("submit", (e) => {
        e.preventDefault();
        const url = ($("music-yt-url").value || "").trim();
        if (!url) return;
        const statusEl = mel("div", { class: "music-status" });
        $("music-yt-results").replaceChildren(
          mel("div", { class: "music-item" },
            mel("div", { class: "music-item__meta" }, mel("strong", {}, "Converting YouTube audio"), mel("span", { class: "music-item__sub" }, url), statusEl))
        );
        startMusicJob({ kind: "youtube", url, format: ytFormat() }, statusEl, $("music-yt-btn"));
      });
    }

    const arlForm = $("music-arl-form");
    if (arlForm) {
      arlForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const v = ($("music-arl-input").value || "").trim();
        if (!v) return;
        await saveArl(v);
      });
    }
    if ($("music-arl-clear")) {
      $("music-arl-clear").addEventListener("click", () => {
        if (confirm("Remove your Deezer ARL cookie from this server?")) saveArl("");
      });
    }
    async function saveArl(value) {
      const btns = arlForm ? arlForm.querySelectorAll("button") : [];
      btns.forEach((b) => { b.disabled = true; });
      if ($("music-account-box")) $("music-account-box").replaceChildren(mel("span", { class: "st-badge st-badge--generating" }, "Saving and checking Deezer account…"));
      try {
        const s = await mapi("/api/music/arl", { arl: value });
        renderMusicStatus(s);
        if ($("music-arl-input")) $("music-arl-input").value = "";
      } catch (e) {
        if ($("music-account-box")) $("music-account-box").replaceChildren(mel("span", { class: "st-badge st-badge--error" }, e.message));
      } finally {
        btns.forEach((b) => { b.disabled = false; });
      }
    }

    if ($("music-autosync-toggle")) {
      $("music-autosync-toggle").addEventListener("click", async () => {
        const btn = $("music-autosync-toggle");
        const next = btn.getAttribute("aria-checked") !== "true";
        btn.setAttribute("aria-checked", String(next));
        try {
          const s = await mapi("/api/music/settings", { auto_sync_phone: next });
          renderMusicStatus(s);
        } catch (e) {
          btn.setAttribute("aria-checked", String(!next));
          toast("error", "Settings", e.message);
        }
      });
    }

    if ($("music-check-btn")) $("music-check-btn").addEventListener("click", () => refreshMusicStatus(true));
    if ($("music-update-btn")) {
      $("music-update-btn").addEventListener("click", async () => {
        const b = $("music-update-btn");
        b.disabled = true;
        if ($("music-update-result")) $("music-update-result").textContent = "Updating yt-dlp and streamrip… (can take a minute)";
        try {
          const r = await mapi("/api/music/tools/update", {});
          if ($("music-update-result")) $("music-update-result").textContent = (r.lines || []).join(" · ");
          if (r.status) renderMusicStatus(r.status);
        } catch (e) {
          if ($("music-update-result")) $("music-update-result").textContent = e.message;
        } finally {
          b.disabled = false;
        }
      });
    }

    if ($("music-lib-up-btn")) {
      $("music-lib-up-btn").addEventListener("click", () => {
        const parts = curLibPath.split("/").filter(Boolean);
        parts.pop();
        loadLibrary(parts.join("/"), ($("music-lib-search") || {}).value || "");
      });
    }
    if ($("music-open-fm-btn")) {
      $("music-open-fm-btn").addEventListener("click", () => {
        if (typeof openWorkspace === "function") openWorkspace(true, "music");
      });
    }
    if ($("music-lib-refresh-btn")) {
      $("music-lib-refresh-btn").addEventListener("click", () => {
        refreshMusicStatus(false);
        loadLibrary(curLibPath, ($("music-lib-search") || {}).value || "");
      });
    }
    if ($("music-lib-search")) {
      $("music-lib-search").addEventListener("input", (e) => {
        clearTimeout(libSearchTimer);
        const val = e.target.value || "";
        libSearchTimer = setTimeout(() => loadLibrary(curLibPath, val), 220);
      });
    }
    if ($("music-sync-all-btn")) $("music-sync-all-btn").addEventListener("click", () => runTwoWay({}));
    if ($("music-sync-confirm-btn")) $("music-sync-confirm-btn").addEventListener("click", () => runTwoWay({ confirm: true }));
    if ($("music-sync-cancel-btn")) {
      $("music-sync-cancel-btn").addEventListener("click", () => { $("music-sync-preview").hidden = true; });
    }
    if ($("music-twoway-toggle")) {
      $("music-twoway-toggle").addEventListener("click", async () => {
        const btn = $("music-twoway-toggle");
        const next = btn.getAttribute("aria-checked") !== "true";
        btn.setAttribute("aria-checked", String(next));
        try {
          renderMusicStatus(await mapi("/api/music/settings", { two_way_auto: next }));
        } catch (e) {
          btn.setAttribute("aria-checked", String(!next));
          toast("error", "Settings", e.message);
        }
      });
    }
  }

  return function loadMusicView() {
    initOnce();
    refreshMusicStatus(false);
  };
})();
