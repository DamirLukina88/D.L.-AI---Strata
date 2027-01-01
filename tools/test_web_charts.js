// tools/test_web_charts.js - charts and diagrams in Ray's answers (serve/web/app-12-chart.js, app-13-diagram.js), the page's own
// code without a browser.  In a browser: test_web_pictures.js.  Run: node tools/test_web_charts.js
"use strict";
const assert = require("assert");
const {appJsText} = require("./web_app_source");
const src = appJsText();
const cut = (from, to) => src.slice(src.indexOf(from), src.indexOf(to, src.indexOf(from)));
const esc = src.split("\n").find((l) => l.startsWith("const esc = "));
const api = new Function(`const icon = () => "", chartWidth = () => 560, diagramFigure = (text) => "<figure>" + text + "</figure>";\n${esc}\n${cut("const CHART_COLOURS", "// as wide as the answers are now")}\n` +
  `${cut("function inline(s)", "// ------------------------------------------------------------------ settings (thinking")}\nreturn {chartData, chartTicks, chartAxis, chartAsText, chartFigure, markdown};`)();
const {chartData, chartTicks, chartAxis, chartAsText, chartFigure, markdown} = api;
const json = (o) => JSON.stringify({type: "bar", title: "T", unit: "kWh", labels: ["a", "b", "c"], series: [{name: "s", values: [1, 2, 3]}], ...o});
const count = (text, part) => text.split(part).length - 1;
const tests = {
  "the page works out the total, not the model"() {
    const power = json({labels: ["Jan", "Feb", "Mar", "Apr", "May", "Jun"], series: [{name: "s", values: [310, 280, 260, 210, 180, 170]}], total: true});
    assert.ok(chartFigure(power).includes("Total: 1,410 kWh"));
    assert.ok(!chartFigure(json({})).includes("Total"));                       // temperatures have no total: only when asked for
    assert.ok(chartFigure(json({series: [{name: "A", values: [1, 2, 3]}, {name: "B", values: [0.1, 0.2, 0]}], total: true})).includes("Total: A 6 kWh · B 0.3 kWh"));
    assert.ok(!chartFigure(json({type: "pie", series: [{values: [1, -2, 3]}]})).includes("Total"));
  },
  "every number is shown as it was written"() {
    const shown = (values, more) => [...chartFigure(json({labels: values.map((_, n) => `L${n}`), series: [{values}], unit: "", ...more}), 640).matchAll(/<td>([^<L]+)<\/td>/g)].map((m) => m[1]);
    for (const [values, want] of [[[12.99, 10.99, 7.99], ["12.99", "10.99", "7.99"]], [[0.125, 0.0845, 0.003], ["0.125", "0.0845", "0.003"]], [[1234.56, 1999.95], ["1,234.56", "1,999.95"]],
      [[1700000000000, 1700000000001], ["1,700,000,000,000", "1,700,000,000,001"]], [[-0, 0.000001], ["0", "0.000001"]], [[1e14 + 1, 2], ["100,000,000,000,001", "2"]],
      [[123456789012345.1, 21.45678912345679], ["123,456,789,012,345.1", "21.45678912345679"]]]) {
      assert.deepStrictEqual(shown(values), want);
      assert.deepStrictEqual(shown(values, {type: "line"}), want);
    }
    const figure = chartFigure(json({unit: "€", series: [{values: [12.99, 10.99, 7.99]}], total: true}), 640);
    assert.ok(figure.includes("Total: 31.97 €") && figure.includes(">12.99</text>") && figure.includes("a\n12.99 €"));
    assert.deepStrictEqual(chartAxis(chartTicks(0, 0.1)), ["0", "0.025", "0.05", "0.075", "0.1"]);
    assert.deepStrictEqual(chartAxis(chartTicks(10.05, 10.95)), ["10", "10.25", "10.5", "10.75", "11"]);
    assert.deepStrictEqual(chartAxis(chartTicks(0, 1.45e9)), ["0", "500M", "1B", "1.5B"]);
    assert.strictEqual(chartFigure(json({series: [{values: [1e15, 1, 2]}]})), "");                  // more digits than a number holds: the block itself
    assert.strictEqual(chartFigure(json({series: [{values: [1e308, 1e308, 2]}]})), "");
    assert.strictEqual(chartFigure(json({labels: Array(60).fill("x"), series: [{values: Array(60).fill(999999999999999)}], total: true})), "");       // nor does its sum
  },
  "copied, a chart is its numbers"() {
    assert.strictEqual(chartAsText(chartData(json({series: [{name: "x", values: [1.5, null, 3]}], total: true}))), "T (kWh)\n\tx\na\t1.5\nb\t\nc\t3\nTotal\t4.5");
  },
  "wrong blocks are no charts"() {
    for (const bad of ["", "{", "[]", "null", json({labels: ["a"]}), json({series: []}), json({labels: []}), json({series: [{values: [1, "x", 3]}]}),
      json({series: [{values: [null, null, null]}]}), json({series: [{values: [1, true, 3]}]}), json({series: Array(9).fill({values: [1, 2, 3]})}), json({labels: Array(61).fill("a"), series: [{values: Array(61).fill(1)}]})]) {
      assert.strictEqual(chartFigure(bad), "", bad.slice(0, 60));
    }
    assert.ok(markdown("```chart\n{oops\n```").includes("{oops"));              // and nothing is hidden
  },
  "numbers in quotes and gaps are fine"() {
    assert.deepStrictEqual(chartData(json({series: [{values: ["1.5", null, 3]}]})).series[0].values, [1.5, null, 3]);
    assert.strictEqual(count(chartFigure(json({series: [{values: [1, null, 3]}]})), "<path"), 2);
  },
  "a pie needs few parts and nothing below zero"() {
    assert.strictEqual(chartData(json({type: "pie"})).type, "pie");
    assert.ok(chartFigure(json({type: "pie"})).includes("33.3%"));
    assert.strictEqual(chartData(json({type: "pie", series: [{values: [1, -2, 3]}]})).type, "bar");
    assert.strictEqual(chartData(json({type: "pie", labels: [..."abcdefg"], series: [{values: [1, 2, 3, 4, 5, 6, 7]}]})).type, "bar");
    for (const values of [[0, 5, 0], [1000000, 1, 1]]) {
      const ring = chartFigure(json({type: "pie", series: [{values}]}));
      assert.ok(!/NaN|undefined/.test(ring) && ring.includes("evenodd"));                             // (nearly) everything is one part: a whole ring
    }
    assert.ok(chartFigure(json({type: "pie", series: [{values: [1000000, 1, 1]}]})).includes("&lt;0.1%"));
    const eight = chartFigure(json({type: "pie", labels: [..."abcdefgh"], series: [{values: [1, 1, 1, 1, 1, 1, 1, 1]}]}));
    assert.ok(eight.includes(">1 (12.5%)</text>") && eight.includes("Total: 8 kWh"));                      // too many parts: bars, with their shares
  },
  "axes: round steps, and bars begin at zero"() {
    assert.deepStrictEqual(chartTicks(0, 310), [0, 100, 200, 300, 400]);
    assert.deepStrictEqual(chartTicks(-3, 6), [-5, -2.5, 0, 2.5, 5, 7.5]);
    assert.ok(chartFigure(json({series: [{values: [98, 99, 100]}]})).includes(">0</text>"));
    assert.ok(!chartFigure(json({type: "line", series: [{values: [98, 99, 100]}]})).includes(">0</text>"));
    assert.ok(!chartFigure(json({type: "line", series: [{values: [-100, -99, -98]}]})).includes(">0</text>"));
    for (const [low, high] of [[0, 0], [5, 5], [-5, -5], [1.7e12, 1.7e12 + 1], [9e14, 9e14], [1e-9, 2e-9], [-3, 9e14]]) {
      const ticks = chartTicks(low, high);
      assert.ok(ticks.length > 1 && ticks.length < 9 && ticks.every((t, n) => !n || t > ticks[n - 1]) && ticks[0] <= low + (high - low) * 1e-9 && ticks.at(-1) >= high, `${low} ${high}: ${ticks}`);
    }
  },
  "a value between two gaps has its dot"() {
    const values = Array.from({length: 20}, (_, n) => (n === 5 ? 9 : n > 8 ? 3 : null));
    assert.strictEqual(count(chartFigure(json({type: "line", labels: values.map(String), series: [{values}]})), "<circle"), 2);          // it and the last
  },
  "no shape has a broken number in it"() {
    const many = Array.from({length: 40}, (_, n) => `Day ${n}`);
    for (const width of [270, 640]) for (const type of ["bar", "line", "pie"]) for (const o of [{}, {series: [{values: [0, 0, 0]}]}, {series: [{values: [-3, 0, 5]}]}, {series: [{values: [7, 7, 7]}]},
      {labels: ["A very long name for a bar", "b", "c"]}, {labels: many, series: [{name: "x", values: many.map((_, n) => n)}, {name: "y", values: many.map((_, n) => -n)}]}, {labels: ["one"], series: [{values: [5]}]}, {series: [{values: [1e9, 2, 0.001]}]}]) {
      const figure = chartFigure(json({type, ...o}), width);
      assert.ok(figure.startsWith("<figure") && !/NaN|undefined|Infinity/.test(figure), `${type} ${width} ${JSON.stringify(o).slice(0, 60)}`);
    }
  },
  "bars keep their shape and their place: many series, long names, large and negative numbers, a narrow phone"() {
    const labels = (n, name) => Array.from({length: n}, (_, i) => `${name}${i}`), wave = (n, k) => Array.from({length: n}, (_, i) => Math.round(Math.sin(i * 1.3 + k) * 1000) / 10);
    for (const width of [240, 270, 640]) for (const n of [1, 3, 8, 12, 24, 30, 60]) for (const rows of [1, 2, 5, 8]) for (const name of ["", "Month ", "A name that is very long "]) for (const size of [1, 1e9]) {
      const figure = chartFigure(json({labels: labels(n, name), series: Array.from({length: rows}, (_, k) => ({name: `s${k}`, values: wave(n, k).map((v) => v * size)}))}), width);
      const at = `${width} px, ${n} labels, ${rows} series, "${name}", times ${size}`, across = Number(figure.match(/viewBox="0 0 (\d+)/)[1]), high = Number(figure.match(/viewBox="0 0 \d+ (\d+)/)[1]);
      assert.ok(across >= width && !/NaN|Infinity|width="-|q-?[\d.]+ -?[\d.]+ -?[\d.]+ --/.test(figure), at);
      for (const [, x, y] of figure.matchAll(/<text x="([-\d.]+)" y="([-\d.]+)"/g)) assert.ok(x >= -0.1 && x <= across + 0.1 && y >= 0 && y <= high, `${at}: a text at ${x} ${y}`);
      for (const [, x0, y0, x1, y1] of figure.matchAll(/<path style="fill[^"]*" d="M([-\d.]+) ([-\d.]+)[VH]([-\d.]+)[^"]*?[VH]([-\d.]+)Z"/g)) {
        for (const v of [x0, x1]) assert.ok(v >= -0.1 && v <= Math.max(across, high) + 0.1, `${at}: a bar at ${v}`);
        assert.ok(y0 >= 0 && y1 >= 0, at);
      }
    }
    // the number below a bar that hangs down does not stand on the label
    const below = [...chartFigure(json({labels: ["Jan", "Feb", "Mar"], series: [{values: [-10, -5, 5]}]}), 270).matchAll(/y="([\d.]+)" text-anchor="middle"[^>]*>(-10|Jan)</g)].map((m) => Number(m[1]));
    assert.ok(Math.abs(below[0] - below[1]) > 12, String(below));
  },
  "names: cut by letters, and nothing that breaks a saved picture"() {
    const d = chartData(json({title: "🔥".repeat(200), labels: ["a\u0000b", "\ud83d", "c"], unit: "x".repeat(99)}));
    assert.ok(d.title.endsWith("🔥…") && [...d.title].length === 160 && d.unit.length === 30);
    assert.deepStrictEqual(d.labels, ["a b", "", "c"]);
    const family = "👨\u200d👩\u200d👧\u200d👦", turned = chartData(json({title: family.repeat(200), labels: ["a\u202e100 USD", "b\u2066\u2069", "c"]}));
    assert.ok(turned.title === family.repeat(159) + "…" && turned.labels[0] === "a100 USD" && turned.labels[1] === "b");
    assert.doesNotThrow(() => encodeURIComponent(chartFigure(json({title: "🔥".repeat(200), labels: ["🔥".repeat(40), "東京の電気料金の合計", "c"]}), 270)));
  },
  "text from the model cannot become HTML"() {
    const evil = '<img src=x onerror=alert(1)>"';
    const figure = chartFigure(json({title: evil, unit: evil, labels: [evil, "b", "c"], series: [{name: evil, values: [1, 2, 3]}, {name: evil, values: [1, 2, 3]}]}));
    assert.ok(!figure.includes("<img") && !/="[^"]*"[^ />=]*onerror/.test(figure));
  },
  "while it is written there is only a note"() {
    assert.ok(markdown("Here:\n```chart\n{\"type\": ", true).includes("Drawing a chart"));
    assert.ok(markdown("```chart\n" + json({})).includes("<figure"));            // the end forgotten, but the answer is complete
    const done = markdown("Here:\n```chart\n" + json({}) + "\n```\nDone.");
    assert.ok(done.includes("<figure") && done.includes("Done."));
    assert.ok(markdown("```mermaid\nA-->", true).includes("Drawing a diagram") && markdown("```MMD x\nA-->B\n```").includes("<figure>A--&gt;B") === false);
    assert.ok(markdown("```MMD x\nA-->B\n```").startsWith("<figure>A-->B"));
    assert.ok(markdown("```chart json\n" + json({}) + "\n```").includes("<figure"));
  },
  "blocks with Windows line ends, and below an item of a list"() {
    const windows = markdown(("Hi\n```chart\n" + json({}) + "\n```\nAfter").replace(/\n/g, "\r\n"));
    assert.ok(windows.includes("<figure") && windows.endsWith("<p>After</p>"));
    const list = markdown("1. Install it:\n   ```bash\n   if x\n     echo hi\n   ```\n1. Costs:\n   ```chart\n   " + json({}) + "\n   ```\n   and a word about them\n1. Done");
    assert.ok(list.includes("<code>if x\n  echo hi</code>") && list.includes("<figure") && !list.includes("```"));
    assert.deepStrictEqual([...list.matchAll(/<ol(?: start="(\d+)")?>/g)].map((m) => Number(m[1] || 1)), [1, 2, 3]);
    assert.ok(markdown("```md\n- a\n  ```js\n  x\n  ```\n```\nEnd").endsWith("<p>End</p>"));                        // a fence inside code that stands at the left
  },
};
const diagrams = () => new Function(`${cut("function ownDiagram", "function cleanDiagram")}\nreturn {ownDiagram, wantsPicture, diagramKind, repairDiagram, withoutAddresses};`)();
tests["a diagram brings no settings and no addresses of its own"] = () => {
  const {ownDiagram, wantsPicture, diagramKind, withoutAddresses} = diagrams(), flow = "flowchart TD\nA --> B";
  assert.strictEqual(ownDiagram('%%{init: {"themeCSS": ".a{fill:url(http://x/)}"}}%%\n' + flow), flow);
  assert.strictEqual(ownDiagram('%%{init: {"themeCSS": "x"}}\n' + flow), "");                                    // never closed: nothing is left of it
  assert.strictEqual(ownDiagram('---\ntitle: My house\nconfig:\n  themeCSS: "x"\n---\n' + flow), "---\ntitle: My house\n---\n" + flow);
  for (const head of ["config: {themeCSS: x}", "title: {a: b}", "title: &x y"]) assert.strictEqual(ownDiagram(`---\n${head}\n---\n${flow}`), flow);
  assert.strictEqual(ownDiagram(flow + "\n%% a remark"), flow + "\n%% a remark");
  for (const t of ['A@{ img: "http://x/" }', 'A@{ "img": "http://x/" }', 'A@{ label: "}", IMG : "http://x/" }', 'A@{ "\\x69mg": "http://x/" }', 'A@{\n  shape: rect\n  img\n: "http://x/" }']) assert.ok(wantsPicture(t), t);
  const begun = performance.now();
  assert.ok(!wantsPicture('A@{ label: "' + "\\".repeat(200000)) && performance.now() - begun < 500);           // the first search took its time by the square of the length
  for (const t of [flow, 'A@{ shape: diamond, label: "img of it" }', 'A["img: no"] --> B', 'A@{ label: "a\\b" }']) assert.ok(!wantsPicture(t), t);
  for (const [text, kind] of [[flow, "flowchart"], ["%% remark\n\nsequenceDiagram\nA->>B: x", "sequencediagram"], ["---\ntitle: x\n---\ngraph LR", "graph"], ["stateDiagram-v2", "statediagram-v2"], ["", ""]]) assert.strictEqual(diagramKind(text), kind);
  assert.strictEqual(withoutAddresses('a{fill:url(#x);marker:url("#y");b:url( \'#z\')}'), 'a{fill:url(#x);marker:url("#y");b:url( \'#z\')}');
  assert.strictEqual(withoutAddresses('@import url("http://x/a.css");a{fill:url(http://x/);b:URL( "//x" );c:url(data:image/png,1)}'), "a{fill:none;b:none;c:none}");
};
tests["the errors Ray's model makes in diagrams are repaired, right ones stay"] = () => {
  const {repairDiagram} = diagrams();
  for (const [written, meant] of [["G | Yes | H[Preheat oven]", "G -->|Yes| H[Preheat oven]"], ["G | No | F", "G -->|No| F"], ["A[Start (now)] --> B{Ready?}", 'A["Start (now)"] --> B{Ready?}'],
    ["B -->|yes (fast)| C([Round])", 'B -->|"yes (fast)"| C([Round])'], ['A["fine (x)"] --> B[(Database)]', null], ["P->>R: Request (LAN)", null], ["A[Start] -->|x| B{d}", null]]) {
    assert.strictEqual(repairDiagram(written), meant || written);
  }
};
console.log("Charts in the answers:");
for (const [name, run] of Object.entries(tests)) { run(); console.log(`  ok ${name}`); }
