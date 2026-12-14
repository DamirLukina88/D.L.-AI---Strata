// serve/web/app-09-workspace.js - part of the web app (see app-01-util.js): the server workspace's file manager and
// uploads.  A classic script, loaded in order by index.html; it shares its globals with the others.
// Select files and folders, then download (one file, or a zip), move, copy, rename (one, or a batch), delete (to the
// trash, with Undo), or unzip.  The work is done by the server (serve/ray_files.py over tools/dl_files.py); a name
// clash comes back as a list of clashes, which wsRunOp asks about (Replace / Keep both / Skip) and sends again.
"use strict";

// ------------------------------------------------------------------ Server Workspace
let wsFiles = [];
let wsRoot = "";                      // the server's active folder, for @path references
let wsRootKind = "workspace";         // "workspace" or "music" (~/Music)
let wsLoadPromise = null;             // the listing being fetched; a reload asked for meanwhile runs after it
let wsLoadAgain = false;
const wsSelected = new Set();         // paths of the ticked files and folders (a folder stands for all inside it)
let wsTrashCount = 0;

function wsRootQuery() {
  return wsRootKind === "workspace" ? "" : `?root=${encodeURIComponent(wsRootKind)}`;
}

function wsRootLabel() {
  return wsRootKind === "music" ? "Music" : "workspace";
}

function updateWorkspaceRootUI() {
  const isMusic = wsRootKind === "music";
  for (const btn of document.querySelectorAll("[data-ws-root]")) {
    btn.setAttribute("aria-selected", String(btn.dataset.wsRoot === wsRootKind));
  }
  if ($("ws-title")) $("ws-title").textContent = isMusic ? "Music Library" : "Server Workspace";
  if ($("ws-dropzone-title")) {
    $("ws-dropzone-title").textContent = isMusic
      ? "Tap here or drop files to upload to Music"
      : "Tap here or drop files to upload to workspace";
  }
  if ($("ws-search")) {
    $("ws-search").placeholder = isMusic ? "Search music files…" : "Search workspace files…";
  }
  if ($("ws-root-drop")) {
    $("ws-root-drop").textContent = isMusic
      ? "Drop here to move to the Music root"
      : "Drop here to move to the workspace root";
  }
}

function setWorkspaceRoot(kind, reload = true) {
  const next = kind === "music" ? "music" : "workspace";
  const changed = next !== wsRootKind;
  wsRootKind = next;
  updateWorkspaceRootUI();
  if (changed) {
    wsSelected.clear();
    wsExpandedFolders.clear();
    wsFiles = [];
    wsTrashCount = 0;
    if ($("ws-search")) $("ws-search").value = "";
    const b = $("ws-trash-count");
    if (b) { b.textContent = "0"; b.hidden = true; }
    if ($("ws-path")) $("ws-path").textContent = next === "music" ? "~/Music" : "Workspace";
  }
  if (reload) loadWorkspaceFiles();
}

function openWorkspace(open = true, rootKind = null) {
  const dlg = $("workspace-dialog");
  if (!dlg) return;
  if (open) {
    if (rootKind) setWorkspaceRoot(rootKind, false);
    else updateWorkspaceRootUI();
    if (typeof dlg.showModal === "function") {
      try { dlg.showModal(); } catch (e) { dlg.setAttribute("open", ""); }
    } else {
      dlg.setAttribute("open", "");
    }
    loadWorkspaceFiles();
  } else {
    if (typeof dlg.close === "function") dlg.close();
    else dlg.removeAttribute("open");
  }
}

// resolves once the listing is current: a call while one is fetched waits for one more fetch after it (a folder
// just made must be in the "Move to…" picker)
function loadWorkspaceFiles() {
  if (wsLoadPromise) { wsLoadAgain = true; return wsLoadPromise; }
  wsLoadPromise = (async () => {
    try {
      do { wsLoadAgain = false; await wsLoadOnce(); } while (wsLoadAgain);
    } finally {
      wsLoadPromise = null;
    }
  })();
  return wsLoadPromise;
}

async function wsLoadOnce() {
  const list = $("ws-file-list");
  const fetchedKind = wsRootKind;
  const label = wsRootLabel();
  if (list && !wsFiles.length) list.innerHTML = `<tr><td colspan="4" class="muted">Loading ${esc(label)} files&hellip;</td></tr>`;
  try {
    const r = await fetch(`api/workspace/files${wsRootQuery()}`, { headers: headers() });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.json();
    if (fetchedKind !== wsRootKind) return;
    wsFiles = data.files || [];
    wsRoot = data.workspace || "";
    const present = new Set(wsFiles.map((f) => f.path));
    for (const p of [...wsSelected]) if (!present.has(p)) wsSelected.delete(p);
    if (data.workspace && $("ws-path")) $("ws-path").textContent = data.workspace;
    renderWorkspaceFiles();
  } catch (err) {
    if (fetchedKind !== wsRootKind) return;
    if (list) list.innerHTML = `<tr><td colspan="4" class="muted">Failed to load ${esc(label)} files: ${esc(err.message)}</td></tr>`;
    toast("error", `${wsRootKind === "music" ? "Music" : "Workspace"} error`, err.message);
  }
  refreshTrashCount();
}

const wsExpandedFolders = new Set();

function fmtWsSize(b) {
  if (b == null || isNaN(b)) return "–";
  if (b > 1048576) return `${(b / 1048576).toFixed(1)} MB`;
  if (b > 1024) return `${(b / 1024).toFixed(0)} KB`;
  return `${b} B`;
}

function buildWorkspaceTree(items, query = "") {
  const root = {
    name: "",
    path: "",
    is_dir: true,
    folders: new Map(),
    files: [],
    totalFiles: 0,
    totalSize: 0,
    hasMatches: false
  };

  function getOrCreateFolder(segments) {
    let curr = root;
    let currPath = "";
    for (const seg of segments) {
      currPath = currPath ? `${currPath}/${seg}` : seg;
      if (!curr.folders.has(seg)) {
        curr.folders.set(seg, {
          name: seg,
          path: currPath,
          is_dir: true,
          folders: new Map(),
          files: [],
          totalFiles: 0,
          totalSize: 0,
          hasMatches: false
        });
      }
      curr = curr.folders.get(seg);
    }
    return curr;
  }

  // Ensure explicit directories are registered
  for (const item of items) {
    if (item.is_dir) {
      const parts = item.path.split("/").filter(Boolean);
      getOrCreateFolder(parts);
    }
  }

  // Place files into folders
  for (const item of items) {
    if (item.is_dir) continue;
    const parts = item.path.split("/").filter(Boolean);
    const fileName = parts.pop() || item.name;
    const parentFolder = parts.length > 0 ? getOrCreateFolder(parts) : root;

    const isMatch = !query || item.name.toLowerCase().includes(query) || item.path.toLowerCase().includes(query);
    if (isMatch) {
      parentFolder.files.push({
        ...item,
        name: fileName
      });
    }
  }

  // Compute recursive totals
  function computeTotals(node) {
    let count = node.files.length;
    let size = node.files.reduce((sum, f) => sum + (f.size || 0), 0);
    let matched = node.files.length > 0;

    for (const child of node.folders.values()) {
      computeTotals(child);
      count += child.totalFiles;
      size += child.totalSize;
      if (child.hasMatches || child.totalFiles > 0) {
        matched = true;
      }
    }

    node.totalFiles = count;
    node.totalSize = size;
    node.hasMatches = matched;
  }

  computeTotals(root);
  return root;
}

// ------------------------------------------------------------------ selection

// the paths that are not inside another of them (a selected folder already takes what is inside it)
function wsOutermost(paths) {
  const set = new Set(paths);
  return [...set].filter((p) => {
    const parts = p.split("/");
    for (let i = 1; i < parts.length; i++) if (set.has(parts.slice(0, i).join("/"))) return false;
    return true;
  }).sort();
}

// ticked itself, or inside a ticked folder
function wsImplied(path) {
  const parts = path.split("/");
  for (let i = 1; i < parts.length; i++) if (wsSelected.has(parts.slice(0, i).join("/"))) return true;
  return false;
}
const wsIsSelected = (path) => wsSelected.has(path) || wsImplied(path);
const wsHasSelectedInside = (path) => [...wsSelected].some((p) => p.startsWith(`${path}/`));

// keep only the outermost ticks: what is inside a ticked folder is implied by it
function wsNormalize() {
  const keep = new Set(wsOutermost([...wsSelected]));
  for (const p of [...wsSelected]) if (!keep.has(p)) wsSelected.delete(p);
}

function wsToggle(path, on) {
  if (on) wsSelected.add(path);
  else wsSelected.delete(path);
  wsNormalize();
  renderWorkspaceFiles();
}

function wsSelectedItems() {
  const byPath = new Map(wsFiles.map((f) => [f.path, f]));
  return wsOutermost([...wsSelected]).map((p) => byPath.get(p) || { path: p, name: p.split("/").pop(), is_dir: false });
}

// every file path in a folder of the workspace tree, its subfolders included
function folderFilePaths(folder) {
  const out = folder.files.map((f) => f.path);
  for (const sub of folder.folders.values()) out.push(...folderFilePaths(sub));
  return out;
}

// the selection bar ("N selected · Download · Move · ...") and the header's "select all" (what the search shows)
function updateWorkspaceSelection(tree, query) {
  const shown = query
    ? [...tree.files.map((f) => f.path), ...[...tree.folders.values()].flatMap(folderFilePaths)]
    : [...[...tree.folders.values()].map((f) => f.path), ...tree.files.map((f) => f.path)];
  const all = $("ws-check-all");
  if (all) {
    const ticked = shown.filter((p) => wsIsSelected(p)).length;
    all.checked = shown.length > 0 && ticked === shown.length;
    all.indeterminate = ticked > 0 && ticked < shown.length;
    all.disabled = shown.length === 0;
    all.onchange = () => {
      for (const p of shown) all.checked ? wsSelected.add(p) : wsSelected.delete(p);
      wsNormalize();
      renderWorkspaceFiles();
    };
  }
  const items = wsOutermost([...wsSelected]);
  const n = items.length;
  if ($("ws-selbar")) $("ws-selbar").hidden = n === 0;
  if ($("ws-sel-count")) $("ws-sel-count").textContent = `${n} item${n === 1 ? "" : "s"} selected`;
  if ($("ws-sel-rename")) $("ws-sel-rename").title = n > 1 ? "Rename these items (find and replace, or a pattern)" : "Rename";
}

// ------------------------------------------------------------------ the table

function renderFolderNode(folder, depth, list, query) {
  if (query && !folder.hasMatches && folder.totalFiles === 0) return;

  const isExpanded = wsExpandedFolders.has(folder.path) || Boolean(query);
  const tr = document.createElement("tr");
  tr.className = `ws-folder-row ${depth > 0 ? "ws-folder-row--nested" : ""}`;
  tr.dataset.expanded = String(isExpanded);
  tr.dataset.path = folder.path;

  const indentPx = 12 + depth * 18;
  const implied = wsImplied(folder.path);

  tr.innerHTML = `
    <td class="ws-file-name-cell" style="padding-left: ${indentPx}px;">
      <input type="checkbox" class="ws-check" aria-label="Select the folder ${esc(folder.name)}">
      <span class="ws-folder-chevron">${isExpanded ? "▼" : "▶"}</span>
      <span class="ws-file-icon">${icon("folder", "st-icon st-icon--sm")}</span>
      <strong class="ws-file-title" title="${esc(folder.path)}">${esc(folder.name)}/</strong>
      <span class="ws-folder-badge">${folder.totalFiles} item${folder.totalFiles === 1 ? "" : "s"}</span>
    </td>
    <td class="num muted small">${fmtWsSize(folder.totalSize)}</td>
    <td class="muted small">–</td>
    <td class="num ws-actions-cell">
      <button type="button" class="st-btn st-btn--icon ws-action-btn ws-more-btn" title="More actions" aria-label="More actions for ${esc(folder.name)}">
        ${icon("more", "st-icon st-icon--sm")}
      </button>
      <button type="button" class="st-btn st-btn--icon ws-action-btn ws-del-btn" title="Delete folder (to the trash)">
        ${icon("trash", "st-icon st-icon--sm")}
      </button>
    </td>
  `;

  tr.querySelector("td").onclick = () => {
    if (wsExpandedFolders.has(folder.path)) {
      wsExpandedFolders.delete(folder.path);
    } else {
      wsExpandedFolders.add(folder.path);
    }
    renderWorkspaceFiles();
  };

  const item = { name: folder.name, path: folder.path, is_dir: true };
  tr.querySelector(".ws-del-btn").onclick = (e) => {
    e.stopPropagation();
    wsTrash([folder.path]);
  };
  tr.querySelector(".ws-more-btn").onclick = (e) => {
    e.stopPropagation();
    wsRowMenu(e.currentTarget, item);
  };

  // ticking a folder selects the folder itself; what is inside shows ticked and greyed
  const box = tr.querySelector(".ws-check");
  box.checked = wsIsSelected(folder.path);
  box.indeterminate = !box.checked && wsHasSelectedInside(folder.path);
  box.disabled = implied;
  box.onclick = (e) => e.stopPropagation();
  box.onchange = () => wsToggle(folder.path, box.checked);

  wsMakeDraggable(tr, folder.path);
  wsMakeDropTarget(tr, folder.path);
  list.appendChild(tr);

  if (isExpanded) {
    const subfolders = Array.from(folder.folders.values()).sort((a, b) => a.name.localeCompare(b.name));
    for (const sub of subfolders) {
      renderFolderNode(sub, depth + 1, list, query);
    }

    const files = folder.files.slice().sort((a, b) => a.name.localeCompare(b.name));
    for (const file of files) {
      renderFileRow(file, depth + 1, list);
    }
  }
}

function renderFileRow(f, depth, list) {
  const tr = document.createElement("tr");
  if (depth > 0) tr.className = "ws-child-row";
  tr.dataset.path = f.path;

  const indentPx = 12 + depth * 18 + (depth > 0 ? 18 : 0);

  const tdName = document.createElement("td");
  tdName.className = "ws-file-name-cell";
  tdName.style.paddingLeft = `${indentPx}px`;

  const fileIcon = f.kind === "image" ? "image" : (f.kind === "audio" ? "music" : "attach");
  const implied = wsImplied(f.path);
  tdName.innerHTML = `
    <input type="checkbox" class="ws-check" aria-label="Select ${esc(f.name)}"${wsIsSelected(f.path) ? " checked" : ""}${implied ? " disabled" : ""}>
    <span class="ws-file-icon">${icon(fileIcon, "st-icon st-icon--sm")}</span>
    <span class="ws-file-title" title="${esc(f.path)}">${esc(f.name)}</span>
  `;
  tdName.querySelector(".ws-check").onchange = (e) => wsToggle(f.path, e.target.checked);
  tr.appendChild(tdName);

  const tdSize = document.createElement("td");
  tdSize.className = "num muted small";
  tdSize.textContent = fmtWsSize(f.size);
  tr.appendChild(tdSize);

  const tdDate = document.createElement("td");
  tdDate.className = "muted small";
  const d = new Date(f.mtime * 1000);
  tdDate.textContent = `${d.toLocaleDateString()} ${d.toLocaleTimeString([], {hour: "2-digit", minute:"2-digit"})}`;
  tr.appendChild(tdDate);

  const tdActions = document.createElement("td");
  tdActions.className = "num ws-actions-cell";

  const btnAttach = document.createElement("button");
  btnAttach.type = "button";
  btnAttach.className = "st-btn st-btn--secondary st-btn--sm ws-action-btn";
  btnAttach.title = "Attach this file to chat prompt";
  btnAttach.innerHTML = `${icon("attach", "st-icon st-icon--sm")}<span>Attach</span>`;
  btnAttach.onclick = () => attachFromWorkspace(f);
  tdActions.appendChild(btnAttach);

  const btnDown = document.createElement("button");
  btnDown.type = "button";
  btnDown.className = "st-btn st-btn--icon ws-action-btn ws-dl-btn";
  btnDown.title = "Download to browser";
  btnDown.innerHTML = icon("download", "st-icon st-icon--sm");
  btnDown.onclick = () => downloadFromWorkspace(f);
  tdActions.appendChild(btnDown);

  const btnMore = document.createElement("button");
  btnMore.type = "button";
  btnMore.className = "st-btn st-btn--icon ws-action-btn ws-more-btn";
  btnMore.title = "More actions";
  btnMore.setAttribute("aria-label", `More actions for ${f.name}`);
  btnMore.innerHTML = icon("more", "st-icon st-icon--sm");
  btnMore.onclick = (e) => wsRowMenu(e.currentTarget, f);
  tdActions.appendChild(btnMore);

  const btnDel = document.createElement("button");
  btnDel.type = "button";
  btnDel.className = "st-btn st-btn--icon ws-action-btn ws-del-btn";
  btnDel.title = "Delete (to the trash)";
  btnDel.innerHTML = icon("trash", "st-icon st-icon--sm");
  btnDel.onclick = () => wsTrash([f.path]);
  tdActions.appendChild(btnDel);

  tr.appendChild(tdActions);
  wsMakeDraggable(tr, f.path);
  list.appendChild(tr);
}

function renderWorkspaceFiles() {
  const list = $("ws-file-list");
  if (!list) return;
  const query = ($("ws-search") ? $("ws-search").value : "").trim().toLowerCase();

  const tree = buildWorkspaceTree(wsFiles, query);

  const allFileCount = wsFiles.filter(f => !f.is_dir).length;
  if ($("ws-count")) {
    $("ws-count").textContent = `${tree.totalFiles} of ${allFileCount} file${allFileCount === 1 ? "" : "s"}`;
  }

  updateWorkspaceSelection(tree, query);

  if (tree.totalFiles === 0 && tree.folders.size === 0) {
    const emptyMsg = wsRootKind === "music"
      ? "Music folder is empty. Download tracks in the Music tab or drop files above to upload."
      : "Workspace is empty. Drop files or folders above to upload.";
    list.innerHTML = `<tr><td colspan="4" class="muted">${query ? "No matching files" : emptyMsg}</td></tr>`;
    return;
  }

  list.innerHTML = "";

  // Render top-level folders
  const topFolders = Array.from(tree.folders.values()).sort((a, b) => a.name.localeCompare(b.name));
  for (const folder of topFolders) {
    renderFolderNode(folder, 0, list, query);
  }

  // Render root-level files
  const rootFiles = tree.files.slice().sort((a, b) => a.name.localeCompare(b.name));
  for (const file of rootFiles) {
    renderFileRow(file, 0, list);
  }
}

// "Attach" puts an @path reference in the Code prompt; D.L. CLI reads the file into the prompt (@file references)
function attachFromWorkspace(f) {
  const ref = `@${wsRoot ? `${wsRoot}/` : ""}${f.path}`;
  if (!/^@[A-Za-z0-9_\-./]+$/.test(ref)) {
    toast("warn", "Cannot attach this file", "An @file reference cannot hold spaces or special characters: rename it first.");
    return;
  }
  const ta = $("code-mobile-input");
  ta.value = `${ta.value.replace(/\s*$/, "")}${ta.value.trim() ? " " : ""}${ref} `;
  openWorkspace(false);
  ta.focus();
  toast("success", "Added to the prompt", f.name);
}

// ------------------------------------------------------------------ downloads

// a single-use link the browser's own download manager fetches: streamed straight to disk, with progress and
// resume, instead of holding the whole file in page memory (large zips failed on mobile)
function wsStartDownload(url, name) {
  // in the Android app the link goes straight to the phone's download manager: the WebView's own download path
  // fetched it first and used up the single-use ticket
  if (window.RayAndroid && typeof window.RayAndroid.downloadFile === "function") {
    if (!window.RayAndroid.downloadFile(new URL(url, location.href).href, name)) throw new Error("the phone refused it");
    return;
  }
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
}

async function downloadFromWorkspace(f, quiet = false) {
  try {
    const r = await fetch("api/workspace/download-ticket", {
      method: "POST", headers: headers(true), body: JSON.stringify({ file: f.path, root: wsRootKind }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const { url } = await r.json();
    wsStartDownload(url, f.name);
    if (!quiet) toast("success", "Download started", f.name);
    return true;
  } catch (err) {
    toast("error", "Download failed", `${f.name}: ${err.message}`);
    return false;
  }
}

// one file downloads as itself; several, or a folder, as one zip the server builds
async function wsDownload(items) {
  if (!items.length) return;
  if (items.length === 1 && !items[0].is_dir) {
    await downloadFromWorkspace(items[0]);
    return;
  }
  try {
    toast("info", "Making a zip…", `${items.length} item${items.length === 1 ? "" : "s"}`, 2000);
    const r = await wsPost("zip-ticket", { paths: items.map((f) => f.path) });
    wsStartDownload(r.url, r.name);
    toast("success", "Download started", `${r.name} (${fmtWsSize(r.size)})`);
  } catch (err) {
    toast("error", "Zip failed", err.message);
  }
}

// ------------------------------------------------------------------ operations

async function wsPost(route, body) {
  const payload = { ...(body || {}), root: wsRootKind };
  const r = await fetch(`api/workspace/${route}`, { method: "POST", headers: headers(true), body: JSON.stringify(payload) });
  let data = {};
  try { data = await r.json(); } catch (e) { /* not JSON */ }
  if (!r.ok) throw new Error((data.error && data.error.message) || `HTTP ${r.status}`);
  return data;
}

// the answers so far for a list of clashes: an answer "for all the rest" fills every one not yet decided.
// Returns the clashes still to ask about.
function wsApplyAnswer(conflicts, decisions, target, choice, forAll) {
  decisions[target] = choice;
  if (forAll) for (const c of conflicts) if (!decisions[c.target]) decisions[c.target] = choice;
  return conflicts.filter((c) => !decisions[c.target]);
}

// a POST that may come back with name clashes: each is asked about, and the request goes again with the answers.
// null when the user cancelled.
async function wsRunOp(route, body) {
  const decisions = {};
  for (let round = 0; round < 10; round++) {
    const r = await wsPost(route, { ...body, decisions });
    if (!r.conflicts || !r.conflicts.length) return r;
    let left = r.conflicts.filter((c) => !decisions[c.target]);
    if (!left.length) return r;                  // answered and still clashing: report, don't loop
    while (left.length) {
      const c = left[0];
      const ans = await wsAskConflict(c, left.length);
      if (!ans) return null;
      left = wsApplyAnswer(r.conflicts, decisions, c.target, ans.choice, ans.forAll);
    }
  }
  throw new Error("the names kept clashing: try again");
}

// "Moved 3 items", with the first error, and an Undo for whatever went to the trash
function wsReport(r, verb, undoIds = []) {
  if (!r) return;
  const n = (r.done || []).length;
  const errs = r.errors || [];
  const skipped = (r.skipped || []).length;
  const note = [skipped ? `${skipped} skipped` : "", errs.length ? errs[0].error : ""].filter(Boolean).join(" · ");
  const ids = [...undoIds, ...(r.trashed || [])];
  const action = ids.length ? { label: "Undo", run: () => wsRestore(ids) } : null;
  if (n) toast(errs.length ? "warn" : "success", `${verb} ${n} item${n === 1 ? "" : "s"}`, note, action ? 8000 : 3500, action);
  else if (errs.length) toast("error", `Nothing ${verb.toLowerCase()}`, note, 6000);
  else if (skipped) toast("info", `Nothing ${verb.toLowerCase()}`, note);
}

async function wsDo(label, fn) {
  try {
    const r = await fn();
    if (r) wsReport(r, label);
    return r;
  } catch (err) {
    toast("error", `${label}: failed`, err.message, 6000);
    return null;
  } finally {
    loadWorkspaceFiles();
  }
}

// delete = to the trash (restorable for 30 days), so there is no confirm: an Undo toast instead
async function wsTrash(paths) {
  paths = wsOutermost(paths);
  if (!paths.length) return;
  try {
    const r = await wsPost("trash", { paths });
    for (const p of paths) {
      wsSelected.delete(p);
      for (const e of [...wsExpandedFolders]) if (e === p || e.startsWith(`${p}/`)) wsExpandedFolders.delete(e);
    }
    const ids = (r.done || []).map((d) => d.id);
    const n = ids.length;
    const errs = r.errors || [];
    if (n) {
      const what = n === 1 ? r.done[0].path.split("/").pop() : `${n} items`;
      toast(errs.length ? "warn" : "success", `Moved ${what} to the trash`, errs.length ? errs[0].error : "",
            8000, { label: "Undo", run: () => wsRestore(ids) });
    } else if (errs.length) {
      toast("error", "Delete failed", errs[0].error, 6000);
    }
  } catch (err) {
    toast("error", "Delete failed", err.message, 6000);
  }
  loadWorkspaceFiles();
}

async function wsRestore(ids) {
  await wsDo("Restored", () => wsRunOp("restore", { ids }));
  if ($("ws-trash-dialog")) wsRenderTrash();
}

async function wsMoveOrCopy(items, copy, dest = null) {
  if (!items.length) return;
  if (dest === null) {
    dest = await wsPickFolder(copy ? "Copy to…" : "Move to…", copy ? "Copy here" : "Move here",
                              copy ? [] : items.filter((f) => f.is_dir).map((f) => f.path));
    if (dest === null) return;
  }
  const r = await wsDo(copy ? "Copied" : "Moved", () => wsRunOp(copy ? "copy" : "move",
                                                                 { paths: items.map((f) => f.path), dest }));
  if (r && !copy) {
    for (const f of items) wsSelected.delete(f.path);
    if (dest) wsExpandedFolders.add(dest);
  }
}

async function wsRename(items) {
  if (!items.length) return;
  if (items.length > 1) return wsBatchRename(items);
  const f = items[0];
  const name = await wsPromptName(`Rename ${f.is_dir ? "folder" : "file"}`, f.name, "Rename", !f.is_dir);
  if (name === null || name === f.name) return;
  const r = await wsDo("Renamed", () => wsRunOp("rename", { path: f.path, name }));
  if (r && r.done && r.done.length && wsSelected.delete(f.path)) wsSelected.add(r.done[0].to);
}

async function wsNewFolder(parent = "") {
  const name = await wsPromptName(parent ? `New folder in ${parent}/` : "New folder", "New folder", "Create", false);
  if (name === null) return null;
  const path = parent ? `${parent}/${name}` : name;
  try {
    await wsPost("mkdir", { path });
    if (parent) wsExpandedFolders.add(parent);
    toast("success", "Folder created", path);
    await loadWorkspaceFiles();
    return path;
  } catch (err) {
    toast("error", "New folder failed", err.message, 6000);
    return null;
  }
}

async function wsUnzip(f) {
  const r = await wsDo("Unzipped", () => wsRunOp("unzip", { path: f.path }));
  if (r && r.done && r.done.length) {
    const folder = r.done[0].to.split("/").slice(0, -1).join("/");
    if (folder) wsExpandedFolders.add(folder);
  }
}

// ------------------------------------------------------------------ small dialogs (above the workspace dialog)

// a modal dialog on top of the open one; resolves with what `wire` hands to done(), or null on Cancel / Escape
function wsModal(title, bodyHtml, wire, wide = false) {
  return new Promise((resolve) => {
    const dlg = document.createElement("dialog");
    dlg.className = `st-dialog ws-sub-dialog${wide ? " ws-sub-dialog--wide" : ""}`;
    dlg.innerHTML = `
      <div class="st-dialog__head"><div class="st-dialog__title-wrap"><span class="st-dialog__title"></span></div></div>
      <div class="st-dialog__body">${bodyHtml}</div>`;
    dlg.querySelector(".st-dialog__title").textContent = title;
    let settled = false;
    const done = (v) => {
      if (settled) return;
      settled = true;
      // the toasts may have moved in here (toast() puts them in the topmost dialog): back to the one below
      const t = dlg.querySelector("#toasts");
      if (t) ([...document.querySelectorAll("dialog[open]")].filter((d) => d !== dlg).pop() || document.body).appendChild(t);
      dlg.close();
      dlg.remove();
      resolve(v);
    };
    dlg.addEventListener("cancel", (e) => { e.preventDefault(); done(null); });
    (($("workspace-dialog") && $("workspace-dialog").open) ? $("workspace-dialog") : document.body).appendChild(dlg);
    wire(dlg, done);
    dlg.showModal();
    const first = dlg.querySelector("input:not([type=checkbox]):not([type=radio]), .ws-primary");
    if (first) first.focus();
  });
}

const wsButtons = (ok, extra = "") => `<div class="ws-sub-actions">${extra}
  <button type="button" class="st-btn st-btn--secondary" data-act="cancel">Cancel</button>
  <button type="button" class="st-btn st-btn--primary ws-primary" data-act="ok">${esc(ok)}</button></div>`;

function wsPromptName(title, initial, okLabel, selectStem = true) {
  return wsModal(title, `
    <input type="text" class="st-input ws-name-input" spellcheck="false" autocomplete="off">
    <div class="muted small ws-name-err" hidden></div>
    ${wsButtons(okLabel)}`, (dlg, done) => {
    const inp = dlg.querySelector(".ws-name-input");
    const err = dlg.querySelector(".ws-name-err");
    inp.value = initial;
    setTimeout(() => {
      inp.focus();
      const dot = initial.lastIndexOf(".");
      inp.setSelectionRange(0, selectStem && dot > 0 ? dot : initial.length);
    }, 0);
    const ok = () => {
      const v = inp.value.trim();
      const bad = !v ? "A name is needed" : /[/\\]/.test(v) ? "A name cannot hold / or \\" : (v === "." || v === "..") ? "Not a name" : "";
      if (bad) { err.textContent = bad; err.hidden = false; return; }
      done(v);
    };
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); ok(); } });
    dlg.querySelector('[data-act="ok"]').onclick = ok;
    dlg.querySelector('[data-act="cancel"]').onclick = () => done(null);
  });
}

function wsConfirm(title, text, okLabel, danger = false) {
  return wsModal(title, `<p class="ws-confirm-text"></p>${wsButtons(okLabel)}`, (dlg, done) => {
    dlg.querySelector(".ws-confirm-text").textContent = text;
    const ok = dlg.querySelector('[data-act="ok"]');
    if (danger) ok.classList.add("ws-danger");
    ok.onclick = () => done(true);
    dlg.querySelector('[data-act="cancel"]').onclick = () => done(null);
  });
}

function wsAskConflict(c, left) {
  const kind = c.existing_is_dir ? "A folder" : "A file";
  return wsModal("Name already in use", `
    <p class="ws-confirm-text">${kind} named <strong>${esc(c.target.split("/").pop())}</strong> is already in
      <span class="ws-mono">${esc(c.target.split("/").slice(0, -1).join("/") || `the ${wsRootLabel()} root`)}</span>.</p>
    <p class="muted small">Replace moves the one there now to the trash.</p>
    ${left > 1 ? `<label class="ws-inline-check"><input type="checkbox" class="ws-check ws-for-all"> Do this for the other ${left - 1} clash${left - 1 === 1 ? "" : "es"}</label>` : ""}
    <div class="ws-sub-actions">
      <button type="button" class="st-btn st-btn--secondary" data-act="cancel">Cancel</button>
      <button type="button" class="st-btn st-btn--secondary" data-act="skip">Skip</button>
      <button type="button" class="st-btn st-btn--secondary" data-act="keep_both">Keep both</button>
      <button type="button" class="st-btn st-btn--primary ws-primary" data-act="replace">Replace</button>
    </div>`, (dlg, done) => {
    const forAll = () => Boolean(dlg.querySelector(".ws-for-all") && dlg.querySelector(".ws-for-all").checked);
    for (const act of ["skip", "keep_both", "replace"]) {
      dlg.querySelector(`[data-act="${act}"]`).onclick = () => done({ choice: act, forAll: forAll() });
    }
    dlg.querySelector('[data-act="cancel"]').onclick = () => done(null);
  });
}

// every folder of the workspace, for the "Move to…" picker; `exclude`: folders that cannot be the target (a folder
// cannot go into itself)
function wsFolderList(exclude = []) {
  const dirs = wsFiles.filter((f) => f.is_dir).map((f) => f.path).sort((a, b) => a.localeCompare(b));
  const blocked = (p) => exclude.some((x) => p === x || p.startsWith(`${x}/`));
  return [{ path: "", depth: 0, blocked: false }, ...dirs.map((p) => ({ path: p, depth: p.split("/").length, blocked: blocked(p) }))];
}

function wsPickFolder(title, okLabel, exclude = []) {
  return wsModal(title, `
    <div class="ws-picker" role="listbox" aria-label="Folders"></div>
    ${wsButtons(okLabel, `<button type="button" class="st-btn st-btn--secondary ws-picker-new" data-act="new">${icon("folder-plus", "st-icon st-icon--sm")}<span>New folder here</span></button><span class="ws-spacer"></span>`)}`,
  (dlg, done) => {
    let chosen = "";
    const box = dlg.querySelector(".ws-picker");
    const draw = () => {
      box.innerHTML = "";
      for (const f of wsFolderList(exclude)) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = `ws-picker-row${f.path === chosen ? " ws-picker-row--on" : ""}`;
        b.style.paddingLeft = `${10 + f.depth * 16}px`;
        b.disabled = f.blocked;
        b.setAttribute("role", "option");
        b.setAttribute("aria-selected", String(f.path === chosen));
        b.innerHTML = `${icon("folder", "st-icon st-icon--sm")}<span></span>`;
        b.querySelector("span").textContent = f.path ? f.path.split("/").pop() : (wsRootKind === "music" ? "Music root" : "Workspace root");
        b.title = f.path || "/";
        b.onclick = () => { chosen = f.path; draw(); };
        b.ondblclick = () => done(f.path);
        box.appendChild(b);
      }
      const ok = dlg.querySelector('[data-act="ok"]');
      if (ok) ok.disabled = wsFolderList(exclude).some((f) => f.path === chosen && f.blocked);
    };
    draw();
    dlg.querySelector('[data-act="new"]').onclick = async () => {
      const made = await wsNewFolder(chosen);
      if (made !== null) { chosen = made; draw(); }
    };
    dlg.querySelector('[data-act="ok"]').onclick = () => done(chosen);
    dlg.querySelector('[data-act="cancel"]').onclick = () => done(null);
  });
}

// several items: find and replace in the names, or a pattern with numbering; the server previews the new names
function wsBatchRename(items) {
  return wsModal(`Rename ${items.length} items`, `
    <div class="ws-tabs" role="tablist">
      <button type="button" class="st-btn st-btn--sm ws-tab ws-tab--on" data-mode="find" role="tab">Find and replace</button>
      <button type="button" class="st-btn st-btn--sm ws-tab" data-mode="pattern" role="tab">Pattern</button>
    </div>
    <div class="ws-br-fields" data-for="find">
      <input type="text" class="st-input ws-br-find" placeholder="Find" spellcheck="false">
      <input type="text" class="st-input ws-br-replace" placeholder="Replace with" spellcheck="false">
      <label class="ws-inline-check"><input type="checkbox" class="ws-check ws-br-regex"> Regular expression</label>
    </div>
    <div class="ws-br-fields" data-for="pattern" hidden>
      <input type="text" class="st-input ws-br-pattern" placeholder="photo-{n:03}" spellcheck="false">
      <label class="ws-inline-field">Start at <input type="number" class="st-input ws-br-start" value="1" min="0" step="1"></label>
      <div class="muted small">{name}: the old name without its extension · {n}: the number ({n:03} pads to 3 digits) · {ext}: the extension. Without {ext}, each file keeps its own.</div>
    </div>
    <div class="ws-table-wrap ws-br-preview-wrap"><table class="st-table ws-table"><thead><tr><th>Now</th><th>New name</th></tr></thead><tbody class="ws-br-preview"></tbody></table></div>
    <div class="muted small ws-br-err" hidden></div>
    ${wsButtons("Rename")}`, (dlg, done) => {
    let mode = "find", timer = null, seq = 0;
    const q = (s) => dlg.querySelector(s);
    const ok = q('[data-act="ok"]');
    const opts = () => mode === "find"
      ? { find: q(".ws-br-find").value, replace: q(".ws-br-replace").value, regex: q(".ws-br-regex").checked }
      : { pattern: q(".ws-br-pattern").value, start: parseInt(q(".ws-br-start").value || "1", 10) || 0 };
    const preview = async () => {
      const mine = ++seq;
      const o = opts();
      const tbody = q(".ws-br-preview");
      const err = q(".ws-br-err");
      if (!(o.find || o.pattern)) {
        tbody.innerHTML = items.map((f) => `<tr><td>${esc(f.name)}</td><td class="muted">${esc(f.name)}</td></tr>`).join("");
        ok.disabled = true;
        err.hidden = true;
        return;
      }
      try {
        const r = await wsPost("batch-rename", { paths: items.map((f) => f.path), ...o, preview: true });
        if (mine !== seq) return;
        const rows = r.preview || [];
        tbody.innerHTML = rows.map((p) => {
          const bad = p.problem && p.problem !== "unchanged" && p.problem !== "exists";
          const note = p.problem === "exists" ? " (exists: you will be asked)" : bad ? ` (${p.problem})` : "";
          return `<tr class="${bad ? "ws-br-bad" : p.problem === "unchanged" ? "muted" : ""}"><td>${esc(p.path.split("/").pop())}</td><td>${esc(p.new_name)}${esc(note)}</td></tr>`;
        }).join("");
        const blocked = rows.some((p) => p.problem && p.problem !== "unchanged" && p.problem !== "exists");
        ok.disabled = blocked || !rows.some((p) => p.problem !== "unchanged");
        err.hidden = !blocked;
        err.textContent = blocked ? "Fix the names marked in red first." : "";
      } catch (e) {
        if (mine !== seq) return;
        ok.disabled = true;
        err.hidden = false;
        err.textContent = e.message;
      }
    };
    const later = () => { clearTimeout(timer); timer = setTimeout(preview, 250); };
    for (const inp of dlg.querySelectorAll("input")) inp.addEventListener("input", later);
    for (const tab of dlg.querySelectorAll(".ws-tab")) {
      tab.onclick = () => {
        mode = tab.dataset.mode;
        for (const t of dlg.querySelectorAll(".ws-tab")) t.classList.toggle("ws-tab--on", t === tab);
        for (const f of dlg.querySelectorAll(".ws-br-fields")) f.hidden = f.dataset.for !== mode;
        q(mode === "find" ? ".ws-br-find" : ".ws-br-pattern").focus();
        preview();
      };
    }
    ok.onclick = async () => {
      ok.disabled = true;
      const r = await wsDo("Renamed", () => wsRunOp("batch-rename", { paths: items.map((f) => f.path), ...opts(), preview: false }));
      if (r) { for (const f of items) wsSelected.delete(f.path); done(r); }
      else ok.disabled = false;
    };
    q('[data-act="cancel"]').onclick = () => done(null);
    preview();
  }, true);
}

// ------------------------------------------------------------------ the trash

async function refreshTrashCount() {
  const fetchedKind = wsRootKind;
  try {
    const r = await fetch(`api/workspace/trash${wsRootQuery()}`, { headers: headers() });
    if (!r.ok) return;
    const count = ((await r.json()).items || []).length;
    if (fetchedKind !== wsRootKind) return;
    wsTrashCount = count;
  } catch (e) { return; }
  const b = $("ws-trash-count");
  if (b) { b.textContent = String(wsTrashCount); b.hidden = wsTrashCount === 0; }
}

function wsOpenTrash() {
  return wsModal("Trash", `
    <p class="muted small ws-trash-note">Deleted items stay here for 30 days, then go for good.</p>
    <div class="ws-table-wrap"><table class="st-table ws-table">
      <thead><tr><th>Item</th><th class="num">Size</th><th>Deleted</th><th class="num">Actions</th></tr></thead>
      <tbody id="ws-trash-list"><tr><td colspan="4" class="muted">Loading&hellip;</td></tr></tbody></table></div>
    <div class="ws-sub-actions">
      <button type="button" class="st-btn st-btn--secondary ws-danger" data-act="empty">${icon("trash", "st-icon st-icon--sm")}<span>Empty trash</span></button>
      <span class="ws-spacer"></span>
      <button type="button" class="st-btn st-btn--primary ws-primary" data-act="cancel">Close</button>
    </div>`, (dlg, done) => {
    dlg.id = "ws-trash-dialog";
    dlg.querySelector('[data-act="cancel"]').onclick = () => done(null);
    dlg.querySelector('[data-act="empty"]').onclick = async () => {
      if (!wsTrashCount) return;
      const yes = await wsConfirm("Empty the trash?", `${wsTrashCount} item${wsTrashCount === 1 ? "" : "s"} will be deleted for good. This cannot be undone.`, "Delete for good", true);
      if (!yes) return;
      await wsDo("Deleted for good", () => wsPost("trash/empty", { all: true }));
      wsRenderTrash();
    };
    wsRenderTrash();
  }, true);
}

async function wsRenderTrash() {
  const list = $("ws-trash-list");
  if (!list) return;
  let items = [];
  try {
    const r = await fetch(`api/workspace/trash${wsRootQuery()}`, { headers: headers() });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    items = (await r.json()).items || [];
  } catch (err) {
    list.innerHTML = `<tr><td colspan="4" class="muted">Failed to load the trash: ${esc(err.message)}</td></tr>`;
    return;
  }
  wsTrashCount = items.length;
  refreshTrashCount();
  if (!items.length) {
    list.innerHTML = `<tr><td colspan="4" class="muted">The trash is empty.</td></tr>`;
    return;
  }
  list.innerHTML = "";
  for (const it of items) {
    const tr = document.createElement("tr");
    const d = new Date(it.deleted * 1000);
    tr.innerHTML = `
      <td class="ws-file-name-cell"><span class="ws-file-icon">${icon(it.is_dir ? "folder" : "attach", "st-icon st-icon--sm")}</span>
        <span class="ws-file-title"></span></td>
      <td class="num muted small">${fmtWsSize(it.size)}</td>
      <td class="muted small">${esc(d.toLocaleDateString())} ${esc(d.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}))}</td>
      <td class="num ws-actions-cell">
        <button type="button" class="st-btn st-btn--secondary st-btn--sm ws-action-btn" data-act="restore">${icon("undo", "st-icon st-icon--sm")}<span>Restore</span></button>
        <button type="button" class="st-btn st-btn--icon ws-action-btn ws-del-btn" data-act="forget" title="Delete for good">${icon("trash", "st-icon st-icon--sm")}</button>
      </td>`;
    const title = tr.querySelector(".ws-file-title");
    title.textContent = it.path + (it.is_dir ? "/" : "");
    title.title = it.path;
    tr.querySelector('[data-act="restore"]').onclick = () => wsRestore([it.id]);
    tr.querySelector('[data-act="forget"]').onclick = async () => {
      const yes = await wsConfirm("Delete for good?", `${it.path} will be deleted for good. This cannot be undone.`, "Delete for good", true);
      if (!yes) return;
      await wsDo("Deleted for good", () => wsPost("trash/empty", { ids: [it.id] }));
      wsRenderTrash();
    };
    list.appendChild(tr);
  }
}

// ------------------------------------------------------------------ the row menu

function wsCloseMenu() {
  const m = document.querySelector(".ws-menu");
  if (m) m.remove();
}

function wsRowMenu(anchor, f) {
  const open = document.querySelector(".ws-menu");
  wsCloseMenu();
  if (open && open.dataset.path === f.path) return;      // a second tap on ⋯ closes it
  const entries = [
    ["Rename", "edit", () => wsRename([f])],
    ["Move to…", "move", () => wsMoveOrCopy([f], false)],
    ["Copy to…", "copy", () => wsMoveOrCopy([f], true)],
    ["Duplicate", "copy", () => wsDo("Duplicated", () => wsPost("duplicate", { paths: [f.path] }))],
  ];
  if (f.is_dir) {
    entries.push(["New folder inside", "folder-plus", () => wsNewFolder(f.path)]);
    entries.push(["Download as zip", "download", () => wsDownload([f])]);
  } else {
    if (/\.zip$/i.test(f.name)) entries.push(["Unzip here", "archive", () => wsUnzip(f)]);
    entries.push(["Download", "download", () => downloadFromWorkspace(f)]);   // on a phone the row has no ⤓
  }
  entries.push(["Delete", "trash", () => wsTrash([f.path])]);
  const menu = document.createElement("div");
  menu.className = "ws-menu";
  menu.setAttribute("role", "menu");
  menu.dataset.path = f.path;
  for (const [label, ic, run] of entries) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "ws-menu__item";
    b.setAttribute("role", "menuitem");
    b.innerHTML = `${icon(ic, "st-icon st-icon--sm")}<span></span>`;
    b.querySelector("span").textContent = label;
    b.onclick = (e) => { e.stopPropagation(); wsCloseMenu(); run(); };
    menu.appendChild(b);
  }
  const host = $("workspace-dialog");
  host.appendChild(menu);
  const a = anchor.getBoundingClientRect(), h = host.getBoundingClientRect();
  const mw = menu.offsetWidth, mh = menu.offsetHeight;
  let top = a.bottom - h.top + 4;
  if (a.bottom + mh + 8 > h.bottom) top = a.top - h.top - mh - 4;     // no room below: open upwards
  menu.style.top = `${Math.max(8, top)}px`;
  menu.style.left = `${Math.max(8, Math.min(a.right - h.left - mw, h.width - mw - 8))}px`;
  const first = menu.querySelector("button");
  if (first) first.focus();
}

document.addEventListener("click", (e) => {
  if (!e.target.closest || (!e.target.closest(".ws-menu") && !e.target.closest(".ws-more-btn"))) wsCloseMenu();
}, true);
// Escape closes the menu only, not the dialog under it (preventDefault stops the dialog's own cancel)
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && document.querySelector(".ws-menu")) { e.preventDefault(); e.stopPropagation(); wsCloseMenu(); }
}, true);

// ------------------------------------------------------------------ drag and drop (desktop): onto a folder row
const WS_DRAG_TYPE = "application/x-ray-ws";
const wsCoarse = () => typeof matchMedia === "function" && matchMedia("(pointer: coarse)").matches;

function wsMakeDraggable(tr, path) {
  if (wsCoarse()) return;
  tr.draggable = true;
  tr.addEventListener("dragstart", (e) => {
    // a selected row drags the whole selection, another row just itself
    const paths = wsIsSelected(path) ? wsOutermost([...wsSelected]) : [path];
    e.dataTransfer.setData(WS_DRAG_TYPE, JSON.stringify(paths));
    e.dataTransfer.setData("text/plain", paths.join("\n"));
    e.dataTransfer.effectAllowed = "copyMove";
    $("workspace-dialog").classList.add("ws-dragging");
  });
  tr.addEventListener("dragend", () => {
    $("workspace-dialog").classList.remove("ws-dragging");
    for (const el of document.querySelectorAll(".ws-drop-on")) el.classList.remove("ws-drop-on");
  });
}

const wsInternalDrag = (e) => Boolean(e.dataTransfer && [...(e.dataTransfer.types || [])].includes(WS_DRAG_TYPE));

function wsMakeDropTarget(el, dest) {
  if (wsCoarse()) return;
  el.addEventListener("dragover", (e) => {
    if (!wsInternalDrag(e)) return;
    e.preventDefault();
    e.stopPropagation();
    e.dataTransfer.dropEffect = e.ctrlKey || e.altKey ? "copy" : "move";
    el.classList.add("ws-drop-on");
  });
  el.addEventListener("dragleave", () => el.classList.remove("ws-drop-on"));
  el.addEventListener("drop", (e) => {
    if (!wsInternalDrag(e)) return;
    e.preventDefault();
    e.stopPropagation();
    el.classList.remove("ws-drop-on");
    $("workspace-dialog").classList.remove("ws-dragging");
    let paths = [];
    try { paths = JSON.parse(e.dataTransfer.getData(WS_DRAG_TYPE)) || []; } catch (err) { return; }
    // onto itself or into its own parent changes nothing
    paths = paths.filter((p) => p !== dest && !dest.startsWith(`${p}/`) && p.split("/").slice(0, -1).join("/") !== dest);
    if (!paths.length) return;
    const byPath = new Map(wsFiles.map((f) => [f.path, f]));
    wsMoveOrCopy(paths.map((p) => byPath.get(p) || { path: p, name: p.split("/").pop() }), e.ctrlKey || e.altKey, dest);
  });
}

// ------------------------------------------------------------------ uploads

async function extractFilesFromDataTransfer(dataTransfer) {
  if (!dataTransfer) return [];
  const items = dataTransfer.items;
  if (!items || !items.length) {
    return [...(dataTransfer.files || [])];
  }

  const files = [];
  async function readEntry(entry, path = "") {
    if (entry.isFile) {
      return new Promise((resolve) => {
        entry.file((f) => {
          f.relativePath = path ? `${path}/${f.name}` : f.name;
          files.push(f);
          resolve();
        }, () => resolve());
      });
    } else if (entry.isDirectory) {
      const dirReader = entry.createReader();
      return new Promise((resolve) => {
        function readBatch() {
          dirReader.readEntries(async (entries) => {
            if (!entries.length) {
              resolve();
              return;
            }
            const nextPath = path ? `${path}/${entry.name}` : entry.name;
            for (const sub of entries) {
              await readEntry(sub, nextPath);
            }
            readBatch();
          }, () => resolve());
        }
        readBatch();
      });
    }
  }

  const promises = [];
  for (let i = 0; i < items.length; i++) {
    const item = items[i];
    if (item.webkitGetAsEntry) {
      const entry = item.webkitGetAsEntry();
      if (entry) promises.push(readEntry(entry));
    } else {
      const f = item.getAsFile();
      if (f) files.push(f);
    }
  }
  await Promise.all(promises);
  return files.length ? files : [...(dataTransfer.files || [])];
}

// prefix: a folder for chat attachments ("uploads/"), so pasted and dropped pictures stay out of the project's own
// files (checkpoints, reviews).  Returns the stored paths, in order, for the @refs.
async function uploadFilesToWorkspace(fileList, prefix = "") {
  if (!fileList || !fileList.length) return [];
  const targetRoot = prefix ? "workspace" : wsRootKind;
  const rootParam = targetRoot !== "workspace" ? `&root=${encodeURIComponent(targetRoot)}` : "";
  const destLabel = targetRoot === "music" ? "Music" : "workspace";
  let count = 0;
  const stored = [];
  for (const file of fileList) {
    try {
      const uploadPath = prefix + (file.relativePath || file.name);
      toast("info", "Uploading…", uploadPath, 1500);
      const r = await fetch(`api/workspace/upload?file=${encodeURIComponent(uploadPath)}${rootParam}`, {
        method: "POST",
        headers: {
          ...headers(),
          "X-Filename": uploadPath,
          "Content-Type": "application/octet-stream"
        },
        body: file
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      stored.push((await r.json().catch(() => ({}))).path || uploadPath);
      count++;
    } catch (err) {
      toast("error", `Failed to upload ${file.name}`, err.message);
    }
  }
  if (count > 0) {
    toast("success", `Uploaded ${count} file${count === 1 ? "" : "s"} to ${destLabel}`, targetRoot === "music" ? "Saved in Music library" : "Saved in server workspace");
    loadWorkspaceFiles();
  }
  return stored;
}

// ------------------------------------------------------------------ wiring

if ($("workspace-btn")) $("workspace-btn").onclick = () => openWorkspace(true);
if ($("code-workspace-btn")) $("code-workspace-btn").onclick = () => openWorkspace(true);
for (const btn of document.querySelectorAll("[data-ws-root]")) {
  btn.onclick = () => setWorkspaceRoot(btn.dataset.wsRoot);
}
if ($("ws-close-btn")) $("ws-close-btn").onclick = () => openWorkspace(false);
if ($("ws-refresh-btn")) $("ws-refresh-btn").onclick = () => loadWorkspaceFiles();
if ($("ws-search")) $("ws-search").oninput = () => renderWorkspaceFiles();
if ($("ws-new-folder-btn")) $("ws-new-folder-btn").onclick = () => wsNewFolder("");
if ($("ws-trash-btn")) $("ws-trash-btn").onclick = () => wsOpenTrash();
if ($("ws-sel-download")) $("ws-sel-download").onclick = () => wsDownload(wsSelectedItems());
if ($("ws-sel-move")) $("ws-sel-move").onclick = () => wsMoveOrCopy(wsSelectedItems(), false);
if ($("ws-sel-copy")) $("ws-sel-copy").onclick = () => wsMoveOrCopy(wsSelectedItems(), true);
if ($("ws-sel-rename")) $("ws-sel-rename").onclick = () => wsRename(wsSelectedItems());
if ($("ws-sel-delete")) $("ws-sel-delete").onclick = () => wsTrash(wsSelectedItems().map((f) => f.path));
if ($("ws-sel-clear")) $("ws-sel-clear").onclick = () => { wsSelected.clear(); renderWorkspaceFiles(); };
if ($("ws-root-drop")) wsMakeDropTarget($("ws-root-drop"), "");
if ($("ws-file-input")) $("ws-file-input").onchange = () => {
  // a copy: clearing the input below empties its FileList while the uploads still await one file after another
  const files = Array.from($("ws-file-input").files);
  $("ws-file-input").value = "";
  uploadFilesToWorkspace(files);
};

const wsDropzone = $("ws-dropzone");
if (wsDropzone) {
  wsDropzone.addEventListener("click", (e) => {
    if (e.target !== $("ws-file-input") && !e.target.closest("label")) {
      $("ws-file-input").click();
    }
  });
  wsDropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      $("ws-file-input").click();
    }
  });
  wsDropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    if (!wsInternalDrag(e)) wsDropzone.classList.add("ws-dropzone--active");
  });
  wsDropzone.addEventListener("dragleave", () => {
    wsDropzone.classList.remove("ws-dropzone--active");
  });
  wsDropzone.addEventListener("drop", async (e) => {
    e.preventDefault();
    wsDropzone.classList.remove("ws-dropzone--active");
    if (wsInternalDrag(e)) return;               // a row dragged here is not an upload
    const files = await extractFilesFromDataTransfer(e.dataTransfer);
    if (files.length) uploadFilesToWorkspace(files);
  });
}

const wsDialog = $("workspace-dialog");
if (wsDialog) {
  wsDialog.addEventListener("dragover", (e) => { e.preventDefault(); });
  wsDialog.addEventListener("drop", async (e) => {
    if (e.target !== wsDropzone && !wsDropzone.contains(e.target)) {
      e.preventDefault();
      if (wsInternalDrag(e)) return;             // a row let go of outside a folder: nothing to do
      const files = await extractFilesFromDataTransfer(e.dataTransfer);
      if (files.length) uploadFilesToWorkspace(files);
    }
  });
  wsDialog.addEventListener("click", (e) => {
    // only a click on the backdrop itself: a synthetic or keyboard click (the dropzone's input.click(), Enter on a
    // button) has clientX = clientY = 0, outside a centred dialog, and closed it
    if (e.target !== wsDialog) return;
    const rect = wsDialog.getBoundingClientRect();
    const isInDialog = (rect.top <= e.clientY && e.clientY <= rect.top + rect.height
      && rect.left <= e.clientX && e.clientX <= rect.left + rect.width);
    if (!isInDialog) openWorkspace(false);
  });
  wsDialog.addEventListener("close", wsCloseMenu);
}
