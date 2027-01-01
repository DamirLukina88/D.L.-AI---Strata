// tools/test_web_charts.js - charts in Ray's answers (serve/web/app-12-chart.js), the page's own code.  Run: node tools/test_web_charts.js
"use strict";
const assert = require("assert");
const {appJsText} = require("./web_app_source");
const src = appJsText();
const cut = (from, to) => src.slice(src.indexOf(from), src.indexOf(to, src.indexOf(from)));
const esc = src.split("\n").find((l) => l.startsWith("const esc = "));
const api = new Function(`const $ = () => null, icon = () => "";\n${esc}\n${cut("const CHART_COLOURS", "// --- the page: what the pointer shows")}\n` +
  `${cut("function inline(s)", "// ------------------------------------------------------------------ settings (thinking")}\nreturn {chartData, chartTicks, chartFigure, markdown};`)();
const {chartData, chartTicks, chartFigure, markdown} = api;
const json = (o) => JSON.stringify({type: "bar", title: "T", unit: "kWh", labels: ["a", "b", "c"], series: [{name: "s", values: [1, 2, 3]}], ...o});
const count = (text, part) => text.split(part).length - 1;
const tests = {
  "the page works out the total, not the model"() {
    const power = json({labels: ["Jan", "Feb", "Mar", "Apr", "May", "Jun"], series: [{name: "s", values: [310, 280, 260, 210, 180, 170]}], total: true});
    assert.ok(chartFigure(power).includes("Total: 1,410 kWh"));
    assert.ok(!chartFigure(json({})).includes("Total"));                       // temperatures have no total: only when asked for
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
    assert.ok(!/NaN|undefined/.test(chartFigure(json({type: "pie", series: [{values: [0, 5, 0]}]}))));
  },
  "axes: round steps, and bars begin at zero"() {
    assert.deepStrictEqual(chartTicks(0, 310), [0, 100, 200, 300, 400]);
    assert.deepStrictEqual(chartTicks(-3, 6), [-5, -2.5, 0, 2.5, 5, 7.5]);
    assert.ok(chartFigure(json({series: [{values: [98, 99, 100]}]})).includes(">0</text>"));
    assert.ok(!chartFigure(json({type: "line", series: [{values: [98, 99, 100]}]})).includes(">0</text>"));
  },
  "every shape is drawn without holes"() {
    const many = Array.from({length: 40}, (_, n) => `Day ${n}`);
    for (const width of [270, 640]) for (const type of ["bar", "line", "pie"]) for (const o of [{}, {series: [{values: [0, 0, 0]}]}, {series: [{values: [-3, 0, 5]}]}, {series: [{values: [7, 7, 7]}]},
      {labels: ["A very long name for a bar", "b", "c"]}, {labels: many, series: [{name: "x", values: many.map((_, n) => n)}, {name: "y", values: many.map((_, n) => -n)}]}, {labels: ["one"], series: [{values: [5]}]}, {series: [{values: [1e9, 2, 0.001]}]}]) {
      const figure = chartFigure(json({type, ...o}), width);
      assert.ok(figure.startsWith("<figure") && !/NaN|undefined|Infinity/.test(figure), `${type} ${width} ${JSON.stringify(o).slice(0, 60)}`);
    }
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
  },
};
tests["the errors Ray's model makes in diagrams are repaired, right ones stay"] = () => {
  const repairDiagram = new Function(`${cut("function repairDiagram", "// Mermaid runs in its strict mode")}\nreturn repairDiagram;`)();
  for (const [written, meant] of [["G | Yes | H[Preheat oven]", "G -->|Yes| H[Preheat oven]"], ["G | No | F", "G -->|No| F"], ["A[Start (now)] --> B{Ready?}", 'A["Start (now)"] --> B{Ready?}'],
    ["B -->|yes (fast)| C([Round])", 'B -->|"yes (fast)"| C([Round])'], ['A["fine (x)"] --> B[(Database)]', null], ["P->>R: Request (LAN)", null], ["A[Start] -->|x| B{d}", null]]) {
    assert.strictEqual(repairDiagram(written), meant || written);
  }
};
console.log("Charts in the answers:");
for (const [name, run] of Object.entries(tests)) { run(); console.log(`  ok ${name}`); }
