// serve/web/app-12-chart.js - part of the web app (see app-01-util.js): charts in Ray's answers.
// Ray writes the numbers in a ```chart block (JSON, see CHART_RULE in tools/dl_prompt.py) and this file draws them as SVG.
// So the picture can only show what stands in the block, and every total is worked out here, not by the model.
// Below the drawing: what the page does with a picture (drawing it again, copying it as text, saving it), for the
// diagrams of app-13-diagram.js too.
// A classic script, loaded in order by index.html; it shares its globals with the others.
"use strict";

const CHART_COLOURS = 8;          // --rc-1 ... --rc-8 in app.css: a fixed order that colour-blind people can tell apart
const CHART_LABELS = 60;
const CHART_SLICES = 6;           // a pie with more parts cannot be read: it becomes bars
const CHART_LARGEST = 1e15;       // beyond about 15 digits a number is not kept as Ray wrote it: such a block is shown as text
const CHART_LETTER = 6.3;         // about the width of a letter of 11 px

// a number as Ray wrote it: 12.99 and not 13 (17 digits are all that a number can have)
const chartNumber = (n) => (n || 0).toLocaleString("en-US", {maximumSignificantDigits: 17});
// in short ("1.45B"), only where there is no room for more: the table and the pointer always have the whole number
const chartShort = (n) => (n || 0).toLocaleString("en-US", {notation: "compact", maximumSignificantDigits: 4});
const chartValue = (n, unit) => n == null ? "–" : chartNumber(n) + (!unit ? "" : /^[%°]/.test(unit) ? unit : ` ${unit}`);
const chartShare = (v, sum) => (v > 0 && v / sum < 0.0005 ? "<0.1%" : `${chartNumber(Math.round(v / sum * 1000) / 10)}%`);

// A sum has as many digits behind the point as its parts: 0.1 + 0.2 is 0.3, not 0.30000000000000004.
const chartDigits = (n) => { const [digits, power = 0] = String(n).split("e"); return Math.max(0, (digits.split(".")[1] || "").length - power); };
const chartSum = (values) => Number(values.reduce((sum, v) => sum + (v || 0), 0).toFixed(Math.max(...values.map((v) => chartDigits(v || 0)))));

// The letters of a text as people see them: an emoji of a family is one, though it is made of seven signs.
const chartLetters = (text) => (typeof Intl.Segmenter === "function" ? [...new Intl.Segmenter("en", {granularity: "grapheme"}).segment(text)].map((s) => s.segment) : [...text]);

// The block as {type, title, unit, labels, series: [{name, values}], total, whole}; null when it is not a chart we can draw.
function chartData(text) {
  let d;
  try { d = JSON.parse(text); } catch (e) { return null; }
  if (!d || typeof d !== "object" || !Array.isArray(d.labels) || !Array.isArray(d.series)) return null;
  // cut by letters, never through an emoji.  What no picture can hold (control characters, half an emoji) is left out, and so
  // are the signs that turn the direction of a text around and could make it look like another
  const word = (x, most = 80) => {
    const letters = chartLetters((typeof x === "string" || typeof x === "number" ? String(x) : "").slice(0, 2000).replace(/\p{Bidi_Control}+/gu, "").replace(/[\p{Cc}\p{Cs}\uFFFE\uFFFF]+/gu, " ").trim());
    return letters.length > most ? letters.slice(0, most - 1).join("") + "…" : letters.join("");
  };
  const number = (x) => (x === null || (typeof x === "string" && !x.trim()) ? null : typeof x === "number" || typeof x === "string" ? Number(x) : NaN);
  const exact = (v) => v === null || v === 0 || (Math.abs(v) >= 1e-9 && Math.abs(v) < CHART_LARGEST);       // false for NaN too
  const labels = d.labels.map((l) => word(l));
  const series = d.series.map((s, n) => ({name: word(s && s.name) || `Series ${n + 1}`, values: ((s && Array.isArray(s.values) && s.values) || []).map(number)}));
  const good = labels.length > 0 && labels.length <= CHART_LABELS && series.length > 0 && series.length <= CHART_COLOURS &&
    series.every((s) => s.values.length === labels.length && s.values.every(exact) && s.values.some((v) => v !== null));
  if (!good) return null;
  const sums = series.map((s) => chartSum(s.values));
  if (!sums.every((t) => Math.abs(t) <= Number.MAX_SAFE_INTEGER)) return null;          // a sum that could not be shown exactly
  // the parts of a whole, which a pie shows; whole is their sum, and then each part has its share
  const whole = d.type === "pie" && series.length === 1 && series[0].values.every((v) => v !== null && v >= 0) ? sums[0] : 0;
  const type = d.type === "line" && labels.length > 1 ? "line" : whole && labels.length <= CHART_SLICES ? "pie" : "bar";
  return {type, title: word(d.title, 160), unit: word(d.unit, 30), labels, series, total: whole || d.total === true ? sums : null, whole};
}

// Round steps that hold every value, and none finer than numbers of this size can show.
function chartTicks(low, high, count = 4) {
  if (low === high) { const room = Math.abs(low) * 0.1; low -= room; high += room || 1; }
  const raw = Math.max((high - low) / count, Math.max(Math.abs(low), Math.abs(high)) * 1e-13), power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].find((m) => m * power >= raw * 0.999) * power;
  const from = Math.floor(low / step + 1e-9), to = Math.ceil(high / step - 1e-9);
  return Array.from({length: to - from + 1}, (_, n) => Number(((from + n) * step).toPrecision(15)));
}
// the axis says millions in short, unless two steps would then look the same
function chartAxis(ticks) {
  const short = ticks.map(chartShort);
  return ticks.some((t) => Math.abs(t) >= 1e6) && new Set(short).size === ticks.length ? short : ticks.map(chartNumber);
}

// how many letters wide a text is: Chinese and Japanese letters and emojis take the room of two
const chartWide = (text) => [...text].reduce((n, c) => n + (/[\u1100-\u11FF\u2E80-\uD7FF\uF900-\uFAFF\uFE30-\uFE6F\uFF00-\uFF60\u{1F000}-\u{3FFFF}]/u.test(c) ? 2 : 1), 0);
function chartCut(text, width) {
  const most = Math.max(3, Math.floor(width / CHART_LETTER));
  if (chartWide(text) <= most) return text;
  let cut = "";
  for (const c of chartLetters(text)) { if (chartWide(cut + c) >= most) break; cut += c; }
  return cut.trimEnd() + "…";
}
const chartText = (x, y, text, extra = "") => `<text x="${x.toFixed(1)}" y="${y.toFixed(1)}" ${extra}>${esc(text)}</text>`;
// a text in the middle of x, moved inwards at the edges of the picture
const chartMiddle = (x, y, text, width, extra = "") => {
  const half = chartWide(text) * CHART_LETTER / 2;
  return chartText(Math.max(half, Math.min(x, width - half)), y, text, `text-anchor="middle"${extra}`);
};
// a bar from the zero line to its value, with a rounded end
function chartBar(x0, y0, x1, y1, side) {
  const w = x1 - x0, h = y1 - y0, r = Math.min(4, w / 2, h / 2), f = (n) => n.toFixed(1);
  if (side === "up") return `M${f(x0)} ${f(y1)}V${f(y0 + r)}q0 ${-r} ${r} ${-r}H${f(x1 - r)}q${r} 0 ${r} ${r}V${f(y1)}Z`;
  if (side === "down") return `M${f(x0)} ${f(y0)}V${f(y1 - r)}q0 ${r} ${r} ${r}H${f(x1 - r)}q${r} 0 ${r} ${-r}V${f(y0)}Z`;
  if (side === "right") return `M${f(x0)} ${f(y0)}H${f(x1 - r)}q${r} 0 ${r} ${r}V${f(y1 - r)}q0 ${r} ${-r} ${r}H${f(x0)}Z`;
  return `M${f(x1)} ${f(y0)}H${f(x0 + r)}q${-r} 0 ${-r} ${r}V${f(y1 - r)}q0 ${r} ${r} ${r}H${f(x1)}Z`;
}
// what the pointer shows over a label: every series at once
const chartTip = (d, i) => esc([d.labels[i], ...d.series.map((s) => `${d.series.length > 1 ? s.name + ": " : ""}${chartValue(s.values[i], d.unit)}` +
  (d.whole ? ` (${chartShare(s.values[i], d.whole)})` : ""))].join("\n"));

function chartRange(d) {
  const all = d.series.flatMap((s) => s.values).filter((v) => v !== null);
  const low = Math.min(...all), high = Math.max(...all);
  // bars start at zero, or their lengths would lie; a line may start near its values when zero is far away
  const zero = d.type === "bar" || (low <= 0 && high >= 0) || Math.min(Math.abs(low), Math.abs(high)) < (high - low) * 2;
  return chartTicks(zero ? Math.min(0, low) : low, zero ? Math.max(0, high) : high);
}

function chartColumns(d, width) {
  const ticks = chartRange(d), names = chartAxis(ticks), left = 10 + Math.max(...names.map((t) => t.length)) * 6.6, one = d.series.length === 1;
  const line = d.type === "line", top = 18, height = 250, bottom = height - (one && !line && ticks[0] < 0 ? 42 : 26);      // below a bar that hangs down stands its number
  const y = (v) => bottom - (v - ticks[0]) / (ticks[ticks.length - 1] - ticks[0]) * (bottom - top);
  const right = width - (line ? 14 : 4), band = (right - left) / d.labels.length, x = (i) => left + band * (i + 0.5), out = [];
  ticks.forEach((t, i) => out.push(`<line class="${t === 0 ? "rc-zero" : "rc-grid"}" x1="${left.toFixed(1)}" x2="${right}" y1="${y(t).toFixed(1)}" y2="${y(t).toFixed(1)}"/>` +
    chartText(left - 6, y(t) + 4, names[i], 'text-anchor="end"')));
  const every = Math.ceil((Math.max(...d.labels.map((l) => Math.min(chartWide(l), 12))) * CHART_LETTER + 8) / band);
  let taken = -99;                                            // where the last label ended
  d.labels.forEach((l, i) => {
    const name = chartCut(l, band * every), half = chartWide(name) * CHART_LETTER / 2, at = Math.max(half, Math.min(x(i), width - half));
    if (i % every || at - half < taken + 3) return;
    taken = at + half;
    out.push(chartMiddle(x(i), height - 8, name, width));
  });
  const say = (i, at, n) => out.push(chartMiddle(x(i), at, chartNumber(n), width, ' class="rc-strong"'));
  if (line) {
    d.series.forEach((s, n) => {
      const v = s.values, last = v.length - 1, seen = (i) => i >= 0 && i <= last && v[i] !== null;
      const highest = v.indexOf(Math.max(...v.filter((m) => m !== null))), told = one ? [highest] : [];
      if (one && seen(last) && Math.abs(x(last) - x(highest)) > (chartNumber(v[last]).length + chartNumber(v[highest]).length) * 3.4 + 6) told.push(last);
      let path = "", pen = "M";
      v.forEach((m, i) => { if (m === null) { pen = "M"; return; } path += `${pen}${x(i).toFixed(1)} ${y(m).toFixed(1)}`; pen = "L"; });
      out.push(`<path class="rc-line" style="stroke:var(--rc-${n + 1})" d="${path}"/>`);
      // a dot for each value while there is room; always for the last, for one that has its number, and for one without neighbours
      v.forEach((m, i) => {
        if (m !== null && (v.length <= 16 || i === last || told.includes(i) || (!seen(i - 1) && !seen(i + 1)))) out.push(`<circle class="rc-dot" style="fill:var(--rc-${n + 1})" cx="${x(i).toFixed(1)}" cy="${y(m).toFixed(1)}" r="4"/>`);
      });
      for (const i of told) say(i, y(v[i]) - 9, v[i]);
    });
  } else {
    const each = band * 0.72 / d.series.length, gap = one ? 0 : each > 6 ? 2 : each > 3.5 ? 1 : 0, thick = Math.min(24, each - gap);
    const all = (thick + gap) * d.series.length - gap;
    d.series.forEach((s, n) => s.values.forEach((v, i) => {
      if (v === null) return;
      const from = x(i) - all / 2 + n * (thick + gap), a = y(Math.max(v, 0)), b = y(Math.min(v, 0));
      if (v !== 0) out.push(`<path style="fill:var(--rc-${n + 1})" d="${chartBar(from, a, from + thick, b, v > 0 ? "up" : "down")}"/>`);
      if (one && band > chartNumber(v).length * 6.6 + 4) say(i, v < 0 ? b + 14 : a - 6, v);
    }));
  }
  d.labels.forEach((_, i) => out.push(`<rect class="rc-hit" x="${(x(i) - band / 2).toFixed(1)}" y="${top}" width="${band.toFixed(1)}" height="${bottom - top}" data-tip="${chartTip(d, i)}"/>`));
  return {height, body: out.join("")};
}

// bars that lie: for long labels, or many
function chartRows(d, width) {
  const ticks = chartRange(d), low = ticks[0], high = ticks[ticks.length - 1], longest = Math.max(...d.labels.map(chartWide)) * CHART_LETTER + 12;
  const above = longest > width * 0.36, names = above ? 0 : longest, head = above ? 16 : 0;        // no room beside the bars: the name stands above them
  const all = d.series.flatMap((s) => s.values).filter((v) => v !== null), say = (v, number) => number(v) + (d.whole ? ` (${chartShare(v, d.whole)})` : "");
  const room = (number) => Math.max(...all.map((v) => say(v, number).length)) * 6.8 + 8;
  const number = room(chartNumber) > width * (low < 0 ? 0.25 : 0.45) ? chartShort : chartNumber, space = room(number);
  const thick = d.series.length === 1 ? 18 : 12, row = head + d.series.length * (thick + 2) + 12, height = d.labels.length * row + 2, left = names + (low < 0 ? space : 0);
  const x = (v) => left + (v - low) / (high - low) * (width - left - space), zero = x(0).toFixed(1), out = [];
  d.labels.forEach((l, i) => {
    const y = i * row + 4 + head, end = y + d.series.length * (thick + 2);
    out.push(above ? chartText(0, y - 5, chartCut(l, width)) : chartText(names - 8, (y + end) / 2 + 3, chartCut(l, names - 8), 'text-anchor="end"'));
    out.push(`<line class="rc-zero" x1="${zero}" x2="${zero}" y1="${y - 3}" y2="${end + 1}"/>`);
    d.series.forEach((s, n) => {
      const v = s.values[i], at = y + n * (thick + 2);
      if (v === null) return;
      if (v !== 0) out.push(`<path style="fill:var(--rc-${n + 1})" d="${chartBar(x(Math.min(v, 0)), at, x(Math.max(v, 0)), at + thick, v > 0 ? "right" : "left")}"/>`);
      out.push(chartText(v < 0 ? x(v) - 5 : x(v) + 5, at + thick / 2 + 4, say(v, number), `class="rc-strong"${v < 0 ? ' text-anchor="end"' : ""}`));
    });
    out.push(`<rect class="rc-hit" x="0" y="${i * row}" width="${width}" height="${row}" data-tip="${chartTip(d, i)}"/>`);
  });
  return {height, body: out.join("")};
}

function chartPie(d, width) {
  const size = 200, r = 88, hole = 52, cx = width / 2, cy = size / 2, values = d.series[0].values, sum = d.whole, out = [];
  const p = (radius, a) => `${(cx + radius * Math.cos(a)).toFixed(2)} ${(cy + radius * Math.sin(a)).toFixed(2)}`;
  const ring = (radius) => `M${p(radius, 0)}A${radius} ${radius} 0 1 1 ${p(radius, Math.PI)}A${radius} ${radius} 0 1 1 ${p(radius, 0)}Z`;
  let turn = -Math.PI / 2;
  values.forEach((v, i) => {
    if (!v) return;
    const end = turn + v / sum * Math.PI * 2, big = end - turn > Math.PI ? 1 : 0;
    // one part that is (nearly) everything is a ring: an arc that ends where it starts would be nothing
    const shape = v / sum > 0.9999 ? `fill-rule="evenodd" d="${ring(r)}${ring(hole)}"`
      : `d="M${p(r, turn)}A${r} ${r} 0 ${big} 1 ${p(r, end)}L${p(hole, end)}A${hole} ${hole} 0 ${big} 0 ${p(hole, turn)}Z"`;
    out.push(`<path class="rc-slice rc-hit" style="fill:var(--rc-${i + 1})" data-tip="${chartTip(d, i)}" ${shape}/>`);
    turn = end;
  });
  const all = chartNumber(sum), letters = Math.min(20, 92 / (all.length * 0.58));                     // it has to fit into the hole
  out.push(chartText(cx, cy - 2, all, `text-anchor="middle" class="rc-big" style="font-size:${letters.toFixed(1)}px"`) + chartText(cx, cy + 16, chartCut(d.unit || "total", 84), 'text-anchor="middle"'));
  return {height: size, body: out.join("")};
}

// the chart as text, for "Copy": its numbers in the form that a table program takes
function chartAsText(d) {
  const plain = (v) => (v === null ? "" : String(v)), rows = [["", ...d.series.map((s) => s.name)], ...d.labels.map((l, i) => [l, ...d.series.map((s) => plain(s.values[i]))])];
  if (d.total) rows.push(["Total", ...d.total.map(plain)]);
  return [(d.title || "Chart") + (d.unit ? ` (${d.unit})` : ""), ...rows.map((row) => row.join("\t"))].join("\n");
}

// The whole figure; "" when the block is no chart (the caller then shows the block itself).
function chartFigure(text, width = 560) {
  const d = chartData(text);
  if (!d) return "";
  const n = d.labels.length, band = (width - 50) / n, longest = Math.max(...d.labels.map(chartWide)) * CHART_LETTER;
  // labels that do not fit under the bars: the bars lie.  Of many short ones (the hours of a day) some are left out instead
  const lies = d.type === "bar" && ((n <= 24 && (longest > 75 || d.whole > 0 || (longest + 6 > band && (n <= 12 || longest > 32)))) || (n <= 12 && band * 0.72 / d.series.length < 5));
  // bars thinner than 2.5 px cannot be seen: then the picture is wider than the answer, and moves sideways in it
  const needs = d.type === "bar" && !lies ? Math.ceil(n * d.series.length * 2.5 / 0.72) + 70 : 0, wide = needs > width * 1.05, across = wide ? needs : width;
  const {height, body} = d.type === "pie" ? chartPie(d, across) : lies ? chartRows(d, across) : chartColumns(d, across);
  const swatch = (i) => `<i style="background:var(--rc-${i + 1})"></i>`;
  const legend = d.type === "pie"
    ? d.labels.map((l, i) => `<span>${swatch(i)}${esc(l)} <b>${esc(chartShare(d.series[0].values[i], d.whole))}</b></span>`)
    : d.series.length > 1 ? d.series.map((s, i) => `<span>${swatch(i)}${esc(s.name)}</span>`) : [];
  const cells = (row, tag) => `<tr>${row.map((c) => `<${tag}>${esc(c)}</${tag}>`).join("")}</tr>`;
  const table = `<table><thead>${cells(["", ...d.series.map((s) => s.name)], "th")}</thead><tbody>` +
    d.labels.map((l, i) => cells([l, ...d.series.map((s) => chartValue(s.values[i], d.unit))], "td")).join("") +
    (d.total ? cells(["Total", ...d.total.map((t) => chartValue(t, d.unit))], "th") : "") + "</tbody></table>";
  const sums = d.total && d.type !== "pie" ? d.total.map((t, i) => (d.series.length > 1 ? `${d.series[i].name} ` : "") + chartValue(t, d.unit)).join(" · ") : "";
  return `<figure class="rc" data-chart="${esc(text)}" data-width="${width}">` +
    `<figcaption><span>${esc(d.title || "Chart")}${d.unit && d.type !== "pie" ? ` <small>${esc(d.unit)}</small>` : ""}</span>` +
    `<button type="button" class="st-btn st-btn--icon" data-chart-save title="Save as a picture" aria-label="Save as a picture">${icon("download")}</button></figcaption>` +
    (legend.length ? `<div class="rc-legend">${legend.join("")}</div>` : "") +
    `<div class="rc-plot${wide ? " rc-plot--wide" : ""}"><svg viewBox="0 0 ${across} ${height}"${wide ? ` style="width:${across}px"` : ""} role="img" aria-label="${esc(d.title || "Chart")}">${body}</svg></div>` +
    (sums ? `<div class="rc-total">Total: ${esc(sums)}</div>` : "") +
    `<details><summary>Table</summary><div class="rc-table">${table}</div></details><pre class="rc-text">${esc(chartAsText(d))}</pre></figure>`;
}

// as wide as the answers are now: a phone gets larger letters that way, not a shrunken picture.  While another tab is
// shown the answers have no width; the window's is the best guess, and redrawCharts corrects it
function chartWidth() {
  const feed = $("code-mobile-messages");
  return Math.max(240, Math.min(640, ((feed && feed.clientWidth) || window.innerWidth - 24) - 70));
}

// ---------------------------------------------------------------- what the page does with charts and diagrams

// Ray's answer is drawn again with every piece that he writes.  A picture that is the same as before keeps its place: an
// opened table stays open, and a diagram that was made larger or moved stays so.
function drawAnswer(box, html) {
  const key = (f) => `${f.dataset.width} ${f.dataset.chart} ${f.dataset.diagram}`, before = [...box.querySelectorAll("figure.rc")];
  const moved = before.map((f) => { const s = f.querySelector(".rc-plot, .rc-scroll"); return s ? [s.scrollLeft, s.scrollTop] : null; });
  box.innerHTML = html;
  if (!before.length) return;
  for (const f of box.querySelectorAll("figure.rc")) {
    const i = before.findIndex((old) => old && key(old) === key(f));
    if (i < 0) continue;
    f.replaceWith(before[i]);
    if (moved[i]) before[i].querySelector(".rc-plot, .rc-scroll").scrollTo(...moved[i]);
    before[i] = null;
  }
}

// One picture in place of another (other colours, another width), opened and large as the one before.
function redrawFigure(el, html) {
  const box = document.createElement("template");
  box.innerHTML = html;
  const now = box.content.firstElementChild, table = el.querySelector("details"), again = now.querySelector("details");
  if (again && table) again.open = table.open;
  if (el.classList.contains("rc--large") || el.dataset.large) {
    if (now.querySelector("[data-diagram-large]")) enlargeDiagram(now, true); else now.dataset.large = "1";        // not drawn yet: later
  }
  el.replaceWith(now);
}

// The answers got another width (the phone was turned, or the Code tab is shown again): charts are drawn for it.
function redrawCharts() {
  const width = chartWidth();
  for (const el of document.querySelectorAll("figure[data-chart]")) {
    if (Math.abs(el.dataset.width - width) > 24) redrawFigure(el, chartFigure(el.dataset.chart, width));
  }
}

// An answer as plain text, for "Copy": what is on the screen, with a chart as its numbers and a diagram as Ray wrote it.
function answerText(el) {
  el.classList.add("rc-as-text");
  try { return el.innerText || el.textContent; } finally { el.classList.remove("rc-as-text"); }
}

if (typeof document !== "undefined" && document.addEventListener) {
  let tip = null;
  const hide = () => { if (tip) tip.hidden = true; };
  const show = (e) => {
    const hit = e.target.closest && e.target.closest("[data-tip]");
    if (!hit) { hide(); return; }
    if (!tip) { tip = document.createElement("div"); tip.className = "rc-tip"; document.body.appendChild(tip); }
    tip.textContent = hit.dataset.tip;
    tip.hidden = false;
    tip.style.left = `${Math.max(4, Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 8))}px`;
    tip.style.top = `${Math.max(8, e.clientY - tip.offsetHeight - 10)}px`;
  };
  document.addEventListener("pointermove", show, {passive: true});
  document.addEventListener("pointerdown", show, {passive: true});
  document.addEventListener("scroll", hide, {passive: true, capture: true});      // or it would stay where the bar was
  document.addEventListener("click", (e) => {
    const save = e.target.closest && e.target.closest("[data-chart-save]");
    if (save) saveFigure(save.closest("figure"));
  });
  const feed = typeof ResizeObserver !== "undefined" && document.getElementById("code-mobile-messages");
  if (feed) new ResizeObserver(() => requestAnimationFrame(redrawCharts)).observe(feed);
}

// The page's letters as text: a saved picture cannot load them, and with other letters the words would not fit their boxes.
let pictureLetters = null;
function pictureFont() {
  pictureLetters ??= Promise.all([...document.styleSheets].flatMap((s) => { try { return [...s.cssRules]; } catch (e) { return []; } })
    .filter((rule) => rule.constructor.name === "CSSFontFaceRule").map(async (rule) => {
      const r = await fetch(new URL(rule.style.getPropertyValue("src").match(/url\(["']?([^"')]+)/)[1], rule.parentStyleSheet.href));
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      let bytes = "";
      for (const b of new Uint8Array(await r.arrayBuffer())) bytes += String.fromCharCode(b);
      return rule.cssText.replace(/url\([^)]*\)/, `url(data:font/woff2;base64,${btoa(bytes)})`);
    })).then((faces) => faces.join("\n")).catch(() => { pictureLetters = null; return ""; });
  return pictureLetters;
}

// A figure as a PNG: its title, its whole legend, the picture in its own size (not as small as a phone shows it) and the total.
async function saveFigure(figure) {
  try {
    const svg = figure.querySelector(".rc-plot svg, .rc-scroll svg"), copy = svg.cloneNode(true), part = svg.viewBox.baseVal, look = getComputedStyle(figure);
    const from = [svg, ...svg.querySelectorAll("*")], to = [copy, ...copy.querySelectorAll("*")];
    from.forEach((el, n) => {                                    // the picture has no style sheet: every mark takes its look along
      const own = getComputedStyle(el);
      for (const key of ["fill", "stroke", "stroke-width", "font-family", "font-size", "font-weight", "opacity", "stroke-linejoin", "stroke-linecap"]) to[n].style.setProperty(key, own.getPropertyValue(key));
    });
    const letters = document.createElementNS("http://www.w3.org/2000/svg", "style");
    letters.textContent = await pictureFont();
    copy.prepend(letters);
    copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    copy.setAttribute("width", part.width);
    copy.setAttribute("height", part.height);
    copy.style.width = copy.style.height = "";
    const picture = new Image();
    picture.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(copy));
    await picture.decode();

    // everything around the picture is measured first: what does not fit into a line goes on in the next one
    const canvas = document.createElement("canvas"), g = canvas.getContext("2d"), wide = Math.max(260, part.width), steps = [];
    const caption = figure.querySelector("figcaption span"), unit = caption.querySelector("small"), name = figure.dataset.chart ? caption.firstChild.textContent.trim() : "";
    const big = `600 15px ${look.fontFamily}`, small = `12px ${look.fontFamily}`, bold = `600 12px ${look.fontFamily}`;
    let y = 16;
    const words = (text, font, high) => {
      g.font = font;
      const lines = [];
      for (const word of text.split(/\s+/)) {
        const more = lines.length ? `${lines[lines.length - 1]} ${word}` : "";
        if (more && g.measureText(more).width <= wide) lines[lines.length - 1] = more; else lines.push(word);
      }
      for (const line of lines) { const at = (y += high); steps.push(() => { g.font = font; g.fillStyle = look.color; g.fillText(line, 16, at - 4, wide); }); }
    };
    if (name) words(name + (unit ? ` (${unit.textContent})` : ""), big, 20);
    let x = 16;
    g.font = small;
    [...figure.querySelectorAll(".rc-legend span")].forEach((entry, n) => {
      const text = entry.textContent, colour = getComputedStyle(entry.querySelector("i")).backgroundColor, need = 15 + g.measureText(text).width;
      if (!n || x + need > wide + 16) { x = 16; y += 18; }
      const at = [x, y];
      steps.push(() => { g.font = small; g.fillStyle = colour; g.fillRect(at[0], at[1] - 11, 10, 10); g.fillStyle = look.color; g.fillText(text, at[0] + 15, at[1] - 2, wide - 15); });
      x += need + 16;
    });
    const top = y + 10;
    y = top + part.height + 4;
    const total = figure.querySelector(".rc-total");
    if (total) words(total.textContent, bold, 18);

    const width = wide + 32, height = y + 14, scale = Math.min(2, 8000 / Math.max(width, height), Math.sqrt(24e6 / (width * height)));       // what a phone can still hold
    canvas.width = Math.ceil(width * scale);
    canvas.height = Math.ceil(height * scale);
    g.scale(scale, scale);
    g.fillStyle = look.backgroundColor;
    g.fillRect(0, 0, width, height);
    for (const step of steps) step();
    g.drawImage(picture, 16, top, part.width, part.height);

    const file = ((name || "Diagram").replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "").slice(0, 60) || "Chart") + ".png";
    if (window.RayAndroid) {                                     // the phone app: its page cannot save a file by itself
      if (typeof window.RayAndroid.savePicture !== "function") toast("info", "Not in this version of the app", "To save a picture, open Ray in the phone's browser, or install the next version of the app.");
      else if (!window.RayAndroid.savePicture(canvas.toDataURL("image/png"), file)) throw new Error("the phone refused it");
      return;
    }
    const blob = await new Promise((done) => canvas.toBlob(done, "image/png"));
    if (!blob) throw new Error("it is too large");
    const link = document.createElement("a");
    link.download = file;
    link.href = URL.createObjectURL(blob);
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
  } catch (e) {
    toast("error", "The picture could not be saved", e.message || String(e));
  }
}
