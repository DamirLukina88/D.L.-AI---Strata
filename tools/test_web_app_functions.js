// tools/test_web_app_functions.js - the web app's own pure functions, cut out of serve/web/app.js and run in Node
// (the other JS tests copy the logic into the test, so they can't catch a change in the page itself).
// Run: node tools/test_web_app_functions.js
"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SRC = require("./web_app_source").appJsText();     // the web app is several scripts (serve/web/app-*.js)

// a top-level `function name(...) { ... }` from app.js, by matching braces (strings and regexes in these functions
// keep their braces balanced)
function cut(name, kind) {
  if (typeof kind !== "string") kind = "function";      // .map(cut) passes the index
  const start = SRC.indexOf(`\n${kind} ${name}(`);
  assert.ok(start >= 0, `app.js has no ${kind} ${name}`);
  let i = SRC.indexOf("{", start), depth = 0;
  for (; i < SRC.length; i++) {
    if (SRC[i] === "{") depth++;
    else if (SRC[i] === "}" && --depth === 0) break;
  }
  return SRC.slice(start + 1, i + 1);
}
const escLine = SRC.split("\n").find((l) => l.startsWith("const esc = "));
const ctx = vm.createContext({});
vm.runInContext([escLine, ...["cleanForSpeech", "chunkText", "mergeSpeechTranscripts", "inline", "blocks", "markdown", "buildWorkspaceTree",
  "folderFilePaths", "wsOutermost", "wsApplyAnswer"].map(cut), "this.api = {esc, cleanForSpeech, chunkText, " +
  "mergeSpeechTranscripts, markdown, buildWorkspaceTree, folderFilePaths, wsOutermost, wsApplyAnswer};"].join("\n"), ctx);
const {cleanForSpeech, chunkText, mergeSpeechTranscripts, markdown, buildWorkspaceTree, folderFilePaths, wsOutermost,
  wsApplyAnswer} = ctx.api;

let n = 0;
const test = (name, fn) => { fn(); n++; console.log(`  ok ${name}`); };
console.log("Web app functions (serve/web/app.js):");

test("cleanForSpeech drops code blocks and keeps the words", () => {
  const out = cleanForSpeech("Here is the fix:\n```js\nconst a = 1;\n```\nIt works now.", "skip");
  assert.ok(!out.includes("const a"), out);
  assert.ok(out.includes("Here is the fix") && out.includes("It works now"), out);
});

test("cleanForSpeech reads a link's label, not its URL", () => {
  const out = cleanForSpeech("See [the docs](https://example.com/docs) for more.");
  assert.ok(out.includes("the docs") && !out.includes("https://"), out);
});

test("chunkText keeps every word and respects the length", () => {
  const text = "One sentence here. ".repeat(40).trim();
  const chunks = chunkText(text, 120);
  assert.ok(chunks.length > 1);
  assert.ok(chunks.every((c) => c.length <= 120), chunks.map((c) => c.length).join(","));
  assert.strictEqual(chunks.join(" ").replace(/\s+/g, " ").trim(), text.replace(/\s+/g, " "));
});

test("mergeSpeechTranscripts joins overlaps without repeating", () => {
  assert.strictEqual(mergeSpeechTranscripts("turn on the", "on the lights"), "turn on the lights");
  assert.strictEqual(mergeSpeechTranscripts("hello", "hello world"), "hello world");      // Android's cumulative text
  assert.strictEqual(mergeSpeechTranscripts("hello world", "world"), "hello world");      // a repeated tail
  assert.strictEqual(mergeSpeechTranscripts("", "hi"), "hi");
});

test("numbered lists with blank lines between the items go on counting", () => {
  const starts = (text) => [...markdown(text).matchAll(/<ol(?: start="(\d+)")?>/g)].map((m) => Number(m[1] ?? 1));
  assert.deepStrictEqual(starts("1. a\n\n2. b\n\n3. c"), [1, 2, 3]);
  assert.deepStrictEqual(starts("1. a\n\n1. b\n\n\n1. c"), [1, 2, 3]);                  // the model writes 1. every time
  assert.deepStrictEqual(starts("1. a\n- x\n2. b"), [1, 2]);
  assert.deepStrictEqual(starts("1. a\n2. b\n\nNew steps:\n\n1. c"), [1, 1]);              // another list
  assert.deepStrictEqual(starts("1. a\n\n## Next\n1. b"), [1, 1]);
  assert.deepStrictEqual(starts("1. a\n   - x\n1. b\n\n   - y\n\n1. c"), [1, 2, 3]);                 // points below the items
  assert.deepStrictEqual(starts("1. a\n\n   more about it\n\n1. b\n\nA new one:\n\n1. c"), [1, 2, 1]);
  assert.deepStrictEqual(starts("1. a\n- x\n1. b"), [1, 1]);                                     // a list of its own in between
  assert.deepStrictEqual(starts("0. a\n1. b\n\n2. c"), [0, 2]);
  assert.deepStrictEqual(starts("12345678901. a"), []);                                          // no list has that many
});

test("markdown escapes HTML in the text", () => {
  const html = markdown("**bold** and <script>alert(1)</script>");
  assert.ok(html.includes("<strong>bold</strong>") || html.includes("<b>bold</b>"), html);
  assert.ok(!html.includes("<script>"), html);
});

test("workspace tree: a folder tick reaches every file inside, subfolders too", () => {
  const files = [
    {path: "a.txt", name: "a.txt", size: 1, mtime: 0},
    {path: "pics/b.jpg", name: "b.jpg", size: 2, mtime: 0},
    {path: "pics/2026/c.jpg", name: "c.jpg", size: 3, mtime: 0},
    {path: "pics", name: "pics", is_dir: true, size: 0, mtime: 0},
  ];
  const tree = buildWorkspaceTree(files, "");
  // arrays made inside the vm context have its Array prototype: copy them out before comparing
  assert.deepStrictEqual(Array.from(tree.files, (f) => f.path), ["a.txt"]);
  const pics = tree.folders.get("pics");
  assert.ok(pics, [...tree.folders.keys()].join(","));
  assert.deepStrictEqual(Array.from(folderFilePaths(pics)).sort(), ["pics/2026/c.jpg", "pics/b.jpg"]);
});

test("file manager: a selected folder takes what is inside it", () => {
  assert.deepStrictEqual(Array.from(wsOutermost(["pics/b.jpg", "pics", "a.txt", "pics/2026/c.jpg", "picsX/d", "a.txt"])),
                         ["a.txt", "pics", "picsX/d"]);
  assert.deepStrictEqual(Array.from(wsOutermost([])), []);
});

test("file manager: an answer for all the rest settles every clash not yet decided", () => {
  const conflicts = [{target: "d/a"}, {target: "d/b"}, {target: "d/c"}];
  const decisions = {};
  let left = wsApplyAnswer(conflicts, decisions, "d/a", "replace", false);
  assert.deepStrictEqual(Array.from(left, (c) => c.target), ["d/b", "d/c"]);
  left = wsApplyAnswer(conflicts, decisions, "d/b", "skip", true);
  assert.strictEqual(left.length, 0);
  assert.deepStrictEqual({...decisions}, {"d/a": "replace", "d/b": "skip", "d/c": "skip"});
});

console.log(`All ${n} web app function tests passed.`);

// "Loading model…" got stuck: a failed POST /load left modelLoading set, so tapping Ray never woke the model again;
// a slash command run while it slept set it too and nothing cleared it
(async () => {
  const calls = [];
  const wctx = vm.createContext({toast() {}, setPill() {}, headers() { return {}; },
                                 fetch: async (url) => { calls.push(url); return {ok: false, status: 401}; }});
  const at = SRC.indexOf("\nasync function wakeModelFromSleep(");
  assert.ok(at >= 0, "app.js has no async function wakeModelFromSleep");
  let i = SRC.indexOf("{", at), depth = 0;
  for (; i < SRC.length; i++) {
    if (SRC[i] === "{") depth++;
    else if (SRC[i] === "}" && --depth === 0) break;
  }
  vm.runInContext("var modelUnloaded = true, modelLoading = false, modelWakeInFlight = false;\n" + SRC.slice(at + 1, i + 1) +
                  "\nthis.wake = wakeModelFromSleep; this.loading = () => modelLoading;", wctx);
  await wctx.wake();
  assert.strictEqual(wctx.loading(), false, "a refused /load must not leave modelLoading set");
  await wctx.wake();
  assert.strictEqual(calls.length, 2, "a second tap must try /load again");
  const idle = SRC.slice(SRC.indexOf("\nfunction codeSetState("));
  assert.ok(/\} else \{[\s\S]{0,400}?if \(modelUnloaded && !modelWakeInFlight\) modelLoading = false;/.test(idle.slice(0, 6000)),
            "codeSetState's idle branch clears modelLoading while the model sleeps");
  console.log("  ok wakeModelFromSleep and codeSetState never leave \"Loading model…\" stuck");
})().catch((e) => { console.error(e); process.exitCode = 1; });

// sensor polling, dialogs and code-block copy (audit 2026-11-18)
(async () => {
  const cutAsync = (name) => {
    const at = SRC.indexOf(`\nasync function ${name}(`);
    assert.ok(at >= 0, `no async function ${name}`);
    let i = SRC.indexOf("{", at), depth = 0;
    for (; i < SRC.length; i++) {
      if (SRC[i] === "{") depth++;
      else if (SRC[i] === "}" && --depth === 0) break;
    }
    return SRC.slice(at + 1, i + 1);
  };
  let release, calls = 0;
  const sctx = vm.createContext({window: {}, headers() { return {}; }, applySensorData() {},
    fetch: () => { calls++; return new Promise((res) => { release = () => res({ok: true, json: async () => ({})}); }); }});
  vm.runInContext("var sensorFetchInFlight = false;\n" + cutAsync("fetchSensorData") + "\nthis.f = fetchSensorData;", sctx);
  const first = sctx.f();
  sctx.f();
  sctx.f();
  assert.strictEqual(calls, 1, "a sensor poll waits for the one in flight");
  release();
  await first;
  sctx.f();
  assert.strictEqual(calls, 2, "the next poll runs once the last one ended");
  release();
  for (const dlg of ["wsDialog", "sensorsDlg", "sensorInfoModal"]) {
    const at = SRC.indexOf(`${dlg}.addEventListener("click", (e) => {`);
    assert.ok(at >= 0, dlg);
    assert.ok(SRC.slice(at, at + 400).includes(`if (e.target !== ${dlg}) return;`),
              `${dlg} closes only on a click on its backdrop`);
  }
  const cp = SRC.indexOf('const cp = e.target.closest("[data-code-copy]");');
  assert.ok(SRC.slice(cp, cp + 500).includes('cp.closest(".st-code")'), "a code block's copy button copies the block");
  console.log("  ok sensor polling, dialog backdrop clicks and code-block copy");
})().catch((e) => { console.error(e); process.exitCode = 1; });

// phone tools from the page: RayAndroid.executeTool blocked the page's thread for as long as a tool ran (a camera shot,
// a sensor monitor of up to an hour); executeToolAsync answers later through window.__rayToolDone
(async () => {
  const win = {};
  const tctx = vm.createContext({window: win, setTimeout, clearTimeout, Map, Promise, JSON, String, Number, Math});
  win.RayAndroid = {executeToolAsync(tool, args, id) {
    setTimeout(() => win.__rayToolDone(id, JSON.stringify({tool, callId: id, result: `ran ${tool}`})), 10);
  }};
  vm.runInContext("const phoneToolWaiters = new Map();\n" + cut("runPhoneToolAsync") + "\nthis.run = runPhoneToolAsync;", tctx);
  const both = await Promise.all([tctx.run({id: "a", tool: "phone_camera_snap", args: {}}),
                                  tctx.run({id: "b", tool: "phone_get_battery", args: {}})]);
  assert.deepStrictEqual(both.map((r) => JSON.parse(r).result), ["ran phone_camera_snap", "ran phone_get_battery"]);
  win.RayAndroid = {executeToolAsync() { throw new Error("gone"); }};
  assert.ok((await tctx.run({id: "c", tool: "x"})).includes("gone"));
  console.log("  ok phone tools run through executeToolAsync without blocking the page");
})().catch((e) => { console.error(e); process.exitCode = 1; });

// Chat settings: a page load (or the drawer) only reads them; with none saved for the running model it shows that
// model's own values and saves nothing - it once saved this browser's copy, a coder's 0.6, for Qwen4 (card: 1.0)
(async () => {
  const kept = {};
  const posts = [];
  let answer;
  const note = {textContent: ""};
  const sctx = vm.createContext({
    store: {get: (k, d) => (k in kept ? kept[k] : d), set: (k, v) => { kept[k] = v; }},
    headers: () => ({}), $: (id) => (id === "s-shared-note" ? note : null),
    fetch: async (url, opts) => {
      if (opts && opts.method === "POST") { posts.push(JSON.parse(opts.body)); return {ok: true, json: async () => ({})}; }
      return {ok: true, json: async () => answer};
    }});
  vm.runInContext([SRC.split("\n").find((l) => l.startsWith("const DEFAULTS = ")),
    "let settings = {...DEFAULTS, temperature: 0.6};", ...["fromShared", "fromModel"].map(cut),
    cut("syncShared", "async function"),
    "this.sync = syncShared; this.now = () => settings;"].join("\n"), sctx);
  answer = {shared: false, defaults: {}, model: "qwen4", model_defaults: {temperature: 1.0, top_p: 0.95, top_k: 20}};
  await sctx.sync();
  assert.deepStrictEqual(posts, [], "nothing is saved on a page load");
  assert.strictEqual(sctx.now().temperature, 1.0, "the drawer shows the model's own values");
  assert.ok(note.textContent.startsWith("Nothing saved"), note.textContent);
  answer = {shared: true, defaults: {temperature: 0.3, top_p: 0.9, top_k: 10}, model: "coder", model_defaults: {}};
  await sctx.sync();
  assert.strictEqual(sctx.now().temperature, 0.3, "the settings saved for the model win");
  assert.ok(note.textContent.startsWith("Saved on the server"), note.textContent);
  assert.deepStrictEqual(posts, []);
  console.log("  ok Chat settings: a page load reads them and saves nothing");
})().catch((e) => { console.error(e); process.exitCode = 1; });
