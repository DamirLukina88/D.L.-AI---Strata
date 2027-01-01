// tools/test_web_pictures.js - charts and diagrams in a real browser (serve/web/app-12-chart.js, app-13-diagram.js): no diagram
// reaches another address, everything can be read on a phone and on a wide screen, and reading aloud, copying, saving and
// enlarging do what they should.  The page comes from a small server of this test, with the headers of serve/server.py.
// Needs Playwright with its Chromium: the one that Ray's browser tools use, or PLAYWRIGHT=<a node_modules folder>; without it
// the test is skipped.  Run: node tools/test_web_pictures.js
"use strict";
const assert = require("assert"), fs = require("fs"), http = require("http"), path = require("path"), {createRequire} = require("module");
const ROOT = path.join(__dirname, ".."), WEB = path.join(ROOT, "serve", "web"), FENCE = "```";
const modules = process.env.PLAYWRIGHT || path.join(process.env.HOME || "", ".local/share/dl-ai/mcp-npm/node_modules");
const policy = fs.readFileSync(path.join(ROOT, "serve", "server.py"), "utf8").match(/"Content-Security-Policy", ((?:"[^"]*"\s*)+)\)/)[1].match(/"[^"]*"/g).map((s) => s.slice(1, -1)).join("");
const types = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".woff2": "font/woff2", ".webmanifest": "application/manifest+json"};

const outside = [];                                   // what "another website" was asked for
const listen = (handler) => new Promise((done) => { const s = http.createServer(handler); s.listen(0, "127.0.0.1", () => done([s, `http://127.0.0.1:${s.address().port}`])); });
const page = (protect) => (q, r) => {
  const at = new URL(q.url, "http://x").pathname, name = path.basename(at);
  const file = at === "/" ? path.join(WEB, "index.html") : at === `/web/${name}` ? path.join(WEB, name) : at === `/fonts/${name}` ? path.join(WEB, "fonts", name) : "";
  if (!file || !fs.existsSync(file)) { r.writeHead(404, {"Content-Type": "application/json"}); r.end("{}"); return; }
  r.writeHead(200, {"Content-Type": at === "/" ? "text/html; charset=utf-8" : types[path.extname(name)] || "text/plain", ...(at === "/" && protect ? {"Content-Security-Policy": policy} : {})});
  r.end(fs.readFileSync(file));
};
const chart = (o) => `${FENCE}chart\n${JSON.stringify({type: "bar", title: "T", labels: ["a", "b"], series: [{name: "s", values: [1, 2]}], ...o})}\n${FENCE}`;
const diagram = (text) => `${FENCE}mermaid\n${text}\n${FENCE}`;
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

(async () => {
  let browser;
  try { browser = await createRequire(modules + "/")("playwright-core").chromium.launch(); } catch (e) { console.log("skipped: no Playwright with Chromium here"); return; }
  const [other, OTHER] = await listen((q, r) => { outside.push(q.url); r.writeHead(200, {"Content-Type": "image/svg+xml", "Access-Control-Allow-Origin": "*"}); r.end('<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"/>'); });
  const [safe, SAFE] = await listen(page(true)), [bare, BARE] = await listen(page(false));
  const open = async (base, width, theme) => {
    const p = await browser.newPage({viewport: {width, height: 800}});
    p.errors = [];
    p.on("pageerror", (e) => p.errors.push(e.message));
    await p.goto(base + "/");
    await p.waitForFunction(() => typeof chartFigure === "function" && typeof codeAssistant === "function");
    await p.evaluate((t) => { window.codeOp = async () => ({}); setTheme(t, false); }, theme);
    return p;
  };
  const show = async (p, text, writing = false) => {
    await p.evaluate(([text, writing]) => { codeFeed().innerHTML = ""; code.cur = null; codeAssistant().text = text; if (writing) codeRenderCur(); else codeEnd(); }, [text, writing]);
    await p.waitForFunction(() => !document.body.textContent.includes("Drawing a diagram…"), null, {timeout: 15000});
  };
  const tests = {
    async "no diagram reaches another address, with the server's rule and without it"() {
      const tricks = [
        `A@{ img: "${OTHER}/1", label: "x", pos: "t", w: 60, h: 60 }\nA --> B`, `A@{ "\\x69mg": "${OTHER}/2", label: "x", pos: "t", w: 60, h: 60 }\nA --> B`,
        `A@{ label: "}", img: "${OTHER}/3", pos: "t", w: 60, h: 60 }\nA --> B`, `A["<img src='${OTHER}/4'>"] --> B["<span style='background-image:url(${OTHER}/5)'>x</span>"]`,
        `A --> B\nstyle A fill:url(${OTHER}/6)`, `A --> B\nclick A href "${OTHER}/7"`];
      const css = `.node rect{fill:url(${OTHER}/8) red;cursor:url(${OTHER}/9),auto;filter:url(${OTHER}/10#x)} .label{background:url(${OTHER}/11)}`;
      const texts = [...tricks.map((t) => "flowchart TD\n" + t), `%%{init: {"themeCSS": "${css}"}}%%\nflowchart TD\nA --> B`, `---\nconfig:\n  themeCSS: "${css}"\n---\nflowchart TD\nA --> B`,
        ...tricks.slice(3, 4).map((t) => `%%{init: {"htmlLabels": true, "flowchart": {"htmlLabels": true}}}%%\nflowchart TD\n${t}`)];
      for (const base of [SAFE, BARE]) {
        const p = await open(base, 1100, "light");
        for (const text of texts) {
          await show(p, diagram(text));
          await p.waitForTimeout(120);
          assert.deepStrictEqual(outside, [], `${base === SAFE ? "with" : "without"} the server's rule: ${text}`);
          assert.strictEqual(await p.evaluate(() => document.querySelectorAll(".cs-text :is(script, img, image, iframe, foreignObject, a[href])").length), 0, text);
        }
        assert.deepStrictEqual(p.errors, []);
        await p.close();
      }
    },
    async "what the page itself needs is not stopped by the server's rule"() {
      const p = await browser.newPage(), stopped = [];
      p.on("console", (m) => { if (/Content Security Policy/.test(m.text())) stopped.push(m.text()); });
      await p.goto(SAFE + "/");
      await p.waitForFunction(() => typeof chartFigure === "function");
      await show(p, diagram("flowchart TD\nA --> B"));
      await p.evaluate(async () => { const i = new Image(); i.src = URL.createObjectURL(new Blob(['<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"/>'], {type: "image/svg+xml"})); await i.decode(); await document.fonts.ready; });
      assert.deepStrictEqual(stopped, []);
      await p.close();
    },
    async "everything can be read, on a phone and on a wide screen"() {
      const texts = {
        "twelve months, five years": chart({labels: MONTHS, series: [1, 2, 3, 4, 5].map((k) => ({name: `202${k}`, values: MONTHS.map((_, i) => 20 + i * k)}))}), line: chart({type: "line"}), pie: chart({type: "pie"}),
        "long names": chart({labels: ["Netflix Premium family plan", "YouTube Premium family"]}), wide: diagram("flowchart LR\n" + [..."ABCDEFG"].map((x, i) => (i ? `${"ABCDEFG"[i - 1]}["Step number ${i - 1}"] --> ${x}["Step number ${i}"]` : "")).join("\n")),
        sequence: diagram("sequenceDiagram\nparticipant B as Browser\nparticipant S as Server\nB->>S: Log in\nS-->>B: Welcome"), state: diagram("stateDiagram-v2\n[*] --> Idle\nIdle --> Busy: go")};
      for (const [width, theme] of [[1100, "dark"], [360, "light"]]) {
        const p = await open(SAFE, width, theme);
        for (const [name, text] of Object.entries(texts)) {
          await show(p, text);
          const seen = await p.evaluate(() => {
            const svg = document.querySelector(".rc-plot svg, .rc-scroll svg"), card = document.querySelector(".rc").getBoundingClientRect(), scale = svg.getBoundingClientRect().width / svg.viewBox.baseVal.width;
            const letters = [...svg.querySelectorAll("text")].filter((t) => t.textContent.trim()).map((t) => parseFloat(getComputedStyle(t.querySelector("tspan") || t).fontSize) * scale);
            return {smallest: Math.min(...letters), card: card.width, over: document.documentElement.scrollWidth - window.innerWidth, feed: codeFeed().clientWidth};
          });
          assert.ok(seen.smallest >= 8.3, `${name}, ${width} px wide: letters of ${seen.smallest.toFixed(1)} px`);
          assert.ok(seen.card <= seen.feed && seen.card >= Math.min(600, seen.feed * 0.8) && seen.over <= 0, `${name}, ${width} px wide: ${JSON.stringify(seen)}`);
        }
        assert.deepStrictEqual(p.errors, []);
        await p.close();
      }
    },
    async "read aloud, copied, saved, enlarged and closed with Back; opened things stay open while Ray writes"() {
      const p = await open(SAFE, 360, "light"), pie = chart({type: "pie", title: "Where the money goes", unit: "€", labels: ["Rent and building costs", "Food and household", "Car and petrol", "Insurance (all)", "Internet"], series: [{name: "Cost", values: [950, 480.5, 210, 130, 40]}]});
      await p.evaluate(() => { window.said = []; window.copied = []; TTSController.speakText = (t) => said.push(cleanForSpeech(t)); window.copyText = (t) => copied.push(t); });
      await show(p, `Here:\n\n${pie}\n\n${diagram('flowchart TD\nA["Start"] --> B["End"]')}`);
      await p.click("[data-code-speak]");
      await p.click(".code-card-action[data-code-copy]");
      const {said, copied} = await p.evaluate(() => ({said, copied}));
      assert.deepStrictEqual(said[0].split(/\n+/), ["Here:", "Here is a chart: Where the money goes.", "Here is a diagram."]);
      assert.ok(copied[0].includes("Food and household\t480.5\n") && copied[0].includes("Total\t1810.5") && copied[0].includes('A["Start"] --> B["End"]'), copied[0]);
      const [saved] = await Promise.all([p.waitForEvent("download"), p.click("[data-chart-save]")]), png = fs.readFileSync(await saved.path());
      assert.strictEqual(saved.suggestedFilename(), "Where-the-money-goes.png");
      assert.ok(png.readUInt32BE(20) > 2 * (200 + 4 * 18), `the legend needs four lines: ${png.readUInt32BE(16)} x ${png.readUInt32BE(20)}`);
      // in the phone app the page cannot save a file by itself: an app that can gets the picture, an older one a word about it
      const inApp = await p.evaluate(async () => {
        const told = [], given = [];
        window.toast = (kind, title) => told.push(title);
        window.RayAndroid = {};
        await saveFigure(document.querySelector("figure[data-chart]"));
        window.RayAndroid = {savePicture: (address, name) => { given.push(address.slice(0, 22), name); return true; }};
        await saveFigure(document.querySelector("figure[data-diagram]"));
        window.RayAndroid = {savePicture: () => false};
        await saveFigure(document.querySelector("figure[data-chart]"));
        delete window.RayAndroid;
        return {told, given};
      });
      assert.deepStrictEqual(inApp, {told: ["Not in this version of the app", "The picture could not be saved"], given: ["data:image/png;base64,", "Diagram.png"]});
      await p.click("[data-diagram-large]");
      assert.deepStrictEqual(await p.evaluate(() => [hasOpenDrawer(), closeOpenDrawer(), document.querySelectorAll(".rc--large").length]), [true, true, 0]);

      await show(p, `${pie}\n\n${diagram("flowchart TD\nA --> B")}\n\nAnd`, true);
      await p.click(".rc summary");
      await p.click("[data-diagram-large]");
      await p.evaluate(() => { code.cur.text += " more"; codeRenderCur(); });
      assert.deepStrictEqual(await p.evaluate(() => [document.querySelector(".rc details").open, document.querySelectorAll(".rc--large").length, document.querySelector(".cs-text").textContent.includes("And more")]), [true, 1, true]);
      assert.deepStrictEqual(p.errors, []);
      await p.close();
    },
    async "dictation takes names from the answer and its pictures, not from a diagram's style sheet"() {
      const p = await open(SAFE, 1100, "light");
      await show(p, `The router is a Mikrotik.\n\n- milk\n- Eggs\n\n${diagram('flowchart TD\nA["Phone asks Jellyfin"] --> B["Nextcloud"]')}\n\n${chart({title: "Power of Proxmox", labels: ["Idle", "Immich"]})}\n\n${FENCE}js\nlet someCode;\n${FENCE}`);
      assert.deepStrictEqual((await p.evaluate(() => namesInView())).split(" ").sort(), ["Idle", "Immich", "Jellyfin", "Mikrotik", "Nextcloud", "Phone", "Proxmox"]);
      await p.close();
    },
    async "the colours are those of the theme, whenever it changes, and a chart is drawn again for another width"() {
      const p = await open(SAFE, 1100, "light");
      await p.evaluate((t) => { codeAssistant().text = t; codeEnd(); setTheme("dark", false); }, `${chart({})}\n\n${diagram("flowchart TD\nA --> B")}`);
      const colours = () => p.evaluate(() => [getComputedStyle(document.querySelector(".rc-scroll .node rect")).fill, getComputedStyle(document.querySelector(".rc-tip, .st-btn")).color && getComputedStyle(document.documentElement).getPropertyValue("--st-surface-2").trim()]);
      const same = async (theme) => {
        await p.evaluate((t) => setTheme(t, false), theme);
        await p.waitForTimeout(700);
        const [box, want] = await colours(), rgb = want.match(/[\da-f]{2}/gi).map((h) => parseInt(h, 16)).join(", ");
        assert.strictEqual(box, `rgb(${rgb})`, theme);
      };
      await p.waitForFunction(() => document.querySelector(".rc-scroll .node rect"), null, {timeout: 15000});
      for (const theme of ["light", "dark", "light"]) await same(theme);
      await p.evaluate(() => document.querySelector("[data-tab=monitor]").click());                      // nobody sees the answers: they have no width
      await p.evaluate((t) => { codeFeed().innerHTML = ""; codeAssistant().text = t; codeEnd(); }, chart({}));
      await p.evaluate(() => document.querySelector("[data-tab=code]").click());
      await p.waitForTimeout(250);
      assert.strictEqual(await p.evaluate(() => Number(document.querySelector("figure[data-chart]").dataset.width)), 640);
      await p.setViewportSize({width: 360, height: 800});
      await p.waitForTimeout(250);
      assert.ok(await p.evaluate(() => Number(document.querySelector("figure[data-chart]").dataset.width)) < 320);
      await p.close();
    },
  };
  console.log("Charts and diagrams in a browser:");
  try {
    for (const [name, run] of Object.entries(tests)) { await run(); console.log(`  ok ${name}`); }
  } finally {
    await browser.close();
    for (const s of [other, safe, bare]) { s.closeAllConnections(); s.close(); }
  }
})().catch((e) => { console.error(e); process.exit(1); });
