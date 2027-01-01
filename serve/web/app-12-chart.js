// serve/web/app-12-chart.js - part of the web app (see app-01-util.js): charts in Ray's answers.
// Ray writes the numbers in a ```chart block (JSON, see CHART_RULE in tools/dl_prompt.py) and this file draws them as SVG.
// So the picture can only show what stands in the block, and every total is worked out here, not by the model.
// A classic script, loaded in order by index.html; it shares its globals with the others.
"use strict";

const CHART_COLOURS = 8;          // --rc-1 ... --rc-8 in app.css: a fixed order that colour-blind people can tell apart
const CHART_LABELS = 60;
const CHART_SLICES = 6;           // a pie with more parts cannot be read: it becomes bars

const chartNumber = (n) => n.toLocaleString("en-US", {maximumFractionDigits: Math.abs(n) < 10 ? 2 : 1});
const chartValue = (n, unit) => n == null ? "–" : chartNumber(n) + (!unit ? "" : /^[%°]/.test(unit) ? unit : ` ${unit}`);

// The block as {type, title, unit, labels, series: [{name, values}], total}; null when it is not a chart we can draw.
function chartData(text) {
  let d;
  try { d = JSON.parse(text); } catch (e) { return null; }
  if (!d || typeof d !== "object" || !Array.isArray(d.labels) || !Array.isArray(d.series)) return null;
  const word = (x) => (typeof x === "string" || typeof x === "number" ? String(x).trim().slice(0, 80) : "");
  const number = (x) => (x === null || x === "" ? null : typeof x === "number" || typeof x === "string" ? Number(x) : NaN);
  const labels = d.labels.map(word);
  const series = d.series.map((s, n) => ({name: word(s && s.name) || `Series ${n + 1}`, values: ((s && Array.isArray(s.values) && s.values) || []).map(number)}));
  const good = labels.length > 0 && labels.length <= CHART_LABELS && series.length > 0 && series.length <= CHART_COLOURS &&
    series.every((s) => s.values.length === labels.length && s.values.every((v) => v === null || Number.isFinite(v)) && s.values.some((v) => v !== null));
  if (!good) return null;
  const sums = series.map((s) => s.values.reduce((sum, v) => sum + (v || 0), 0));
  const parts = series.length === 1 && labels.length <= CHART_SLICES && series[0].values.every((v) => v !== null && v >= 0) && sums[0] > 0;
  const type = d.type === "line" ? (labels.length > 1 ? "line" : "bar") : d.type === "pie" && parts ? "pie" : "bar";
  return {type, title: word(d.title), unit: word(d.unit).slice(0, 12), labels, series, total: d.type === "pie" || d.total === true ? sums : null};
}

// Round steps that hold every value, zero included for bars.
function chartTicks(low, high, count = 4) {
  if (low === high) { low -= 1; high += 1; }
  const raw = (high - low) / count, power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].find((m) => m * power >= raw * 0.999) * power;
  const from = Math.floor(low / step + 1e-9), to = Math.ceil(high / step - 1e-9);
  return Array.from({length: to - from + 1}, (_, n) => Number(((from + n) * step).toPrecision(12)));
}

const chartText = (x, y, text, extra = "") => `<text x="${x.toFixed(1)}" y="${y.toFixed(1)}" ${extra}>${esc(text)}</text>`;
const chartCut = (text, width) => { const most = Math.max(3, Math.floor(width / 6.3)); return text.length <= most ? text : text.slice(0, most - 1) + "…"; };
// a bar from the zero line to its value, with a rounded end
function chartBar(x0, y0, x1, y1, side) {
  const w = x1 - x0, h = y1 - y0, r = Math.min(4, w / 2, h / 2), f = (n) => n.toFixed(1);
  if (side === "up") return `M${f(x0)} ${f(y1)}V${f(y0 + r)}q0 ${-r} ${r} ${-r}H${f(x1 - r)}q${r} 0 ${r} ${r}V${f(y1)}Z`;
  if (side === "down") return `M${f(x0)} ${f(y0)}V${f(y1 - r)}q0 ${r} ${r} ${r}H${f(x1 - r)}q${r} 0 ${r} ${-r}V${f(y0)}Z`;
  if (side === "right") return `M${f(x0)} ${f(y0)}H${f(x1 - r)}q${r} 0 ${r} ${r}V${f(y1 - r)}q0 ${r} ${-r} ${r}H${f(x0)}Z`;
  return `M${f(x1)} ${f(y0)}H${f(x0 + r)}q${-r} 0 ${-r} ${r}V${f(y1 - r)}q0 ${r} ${r} ${r}H${f(x1)}Z`;
}
// what the pointer shows over a label: every series at once
const chartTip = (d, i) => esc([d.labels[i], ...d.series.map((s) => `${d.series.length > 1 ? s.name + ": " : ""}${chartValue(s.values[i], d.unit)}`)].join("\n"));

function chartRange(d) {
  const all = d.series.flatMap((s) => s.values).filter((v) => v !== null);
  const low = Math.min(...all), high = Math.max(...all);
  // bars start at zero, or their lengths would lie; a line may start near its values when zero is far away
  const zero = d.type === "bar" || low <= 0 || low < (high - low) * 2;
  return chartTicks(zero ? Math.min(0, low) : low, zero ? Math.max(0, high) : high);
}

function chartColumns(d, width) {
  const ticks = chartRange(d), left = 10 + Math.max(...ticks.map((t) => chartNumber(t).length)) * 6.6, top = 18, height = 250, bottom = height - 26;
  const y = (v) => bottom - (v - ticks[0]) / (ticks[ticks.length - 1] - ticks[0]) * (bottom - top);
  const right = width - (d.type === "line" ? 14 : 4), band = (right - left) / d.labels.length, out = [];
  for (const t of ticks) out.push(`<line class="${t === 0 ? "rc-zero" : "rc-grid"}" x1="${left}" x2="${right}" y1="${y(t).toFixed(1)}" y2="${y(t).toFixed(1)}"/>` + chartText(left - 6, y(t) + 4, chartNumber(t), 'text-anchor="end"'));
  const every = Math.ceil((Math.max(...d.labels.map((l) => Math.min(l.length, 12))) * 6.3 + 8) / band);
  const x = (i) => left + band * (i + 0.5);
  d.labels.forEach((l, i) => { if (i % every === 0) out.push(chartText(x(i), height - 8, chartCut(l, band * every), 'text-anchor="middle"')); });
  if (d.type === "line") {
    d.series.forEach((s, n) => {
      let path = "", pen = "M";
      s.values.forEach((v, i) => { if (v === null) { pen = "M"; return; } path += `${pen}${x(i).toFixed(1)} ${y(v).toFixed(1)}`; pen = "L"; });
      out.push(`<path class="rc-line" style="stroke:var(--rc-${n + 1})" d="${path}"/>`);
      s.values.forEach((v, i) => { if (v !== null && (d.labels.length <= 16 || i === s.values.length - 1)) out.push(`<circle class="rc-dot" style="fill:var(--rc-${n + 1})" cx="${x(i).toFixed(1)}" cy="${y(v).toFixed(1)}" r="4"/>`); });
    });
    if (d.series.length === 1) {                              // its highest and its last value
      const v = d.series[0].values, highest = v.indexOf(Math.max(...v.filter((n) => n !== null))), last = v.length - 1;
      for (const i of new Set([highest, last])) if (v[i] !== null && (i === highest || Math.abs(x(i) - x(highest)) > 50)) out.push(chartText(Math.min(x(i), width - 20), y(v[i]) - 9, chartNumber(v[i]), 'text-anchor="middle" class="rc-strong"'));
    }
  } else {
    const thick = Math.min(24, (band * 0.72 - 2 * (d.series.length - 1)) / d.series.length), all = thick * d.series.length + 2 * (d.series.length - 1);
    d.series.forEach((s, n) => s.values.forEach((v, i) => {
      if (v === null || v === 0) return;
      const from = x(i) - all / 2 + n * (thick + 2), a = y(Math.max(v, 0)), b = y(Math.min(v, 0));
      out.push(`<path style="fill:var(--rc-${n + 1})" d="${chartBar(from, a, from + thick, b, v > 0 ? "up" : "down")}"/>`);
      if (d.series.length === 1 && band > chartNumber(v).length * 6.6 + 4) out.push(chartText(x(i), v > 0 ? a - 6 : b + 14, chartNumber(v), 'text-anchor="middle" class="rc-strong"'));
    }));
  }
  d.labels.forEach((_, i) => out.push(`<rect class="rc-hit" x="${(x(i) - band / 2).toFixed(1)}" y="${top}" width="${band.toFixed(1)}" height="${bottom - top}" data-tip="${chartTip(d, i)}"/>`));
  return {height, body: out.join("")};
}

// bars that lie: for long labels, or many
function chartRows(d, width) {
  const names = Math.min(width * 0.36, Math.max(...d.labels.map((l) => l.length)) * 6.3 + 12), one = d.series.length === 1, thick = one ? 18 : 12;
  const row = d.series.length * (thick + 2) + 12, height = d.labels.length * row + 6, ticks = chartRange(d), out = [];
  const space = Math.max(...d.series.flatMap((s) => s.values).map((v) => (v === null ? 0 : chartNumber(v).length))) * 6.8 + 8;
  const low = ticks[0], high = ticks[ticks.length - 1], left = names + (low < 0 ? space : 0);
  const x = (v) => left + (v - low) / (high - low) * (width - left - space);
  out.push(`<line class="rc-zero" x1="${x(0).toFixed(1)}" x2="${x(0).toFixed(1)}" y1="0" y2="${height}"/>`);
  d.labels.forEach((l, i) => {
    const y = i * row + 8;
    out.push(chartText(names - 8, y + (row - 12) / 2 + 3, chartCut(l, names - 8), 'text-anchor="end"'));
    d.series.forEach((s, n) => {
      const v = s.values[i], at = y + n * (thick + 2);
      if (v === null) return;
      if (v !== 0) out.push(`<path style="fill:var(--rc-${n + 1})" d="${chartBar(x(Math.min(v, 0)), at, x(Math.max(v, 0)), at + thick, v > 0 ? "right" : "left")}"/>`);
      out.push(chartText(v < 0 ? x(v) - 5 : x(v) + 5, at + thick / 2 + 4, chartNumber(v), `class="rc-strong"${v < 0 ? ' text-anchor="end"' : ""}`));
    });
    out.push(`<rect class="rc-hit" x="0" y="${y - 6}" width="${width}" height="${row}" data-tip="${chartTip(d, i)}"/>`);
  });
  return {height, body: out.join("")};
}

function chartPie(d, width) {
  const size = 200, r = 88, hole = 52, cx = width / 2, cy = size / 2, values = d.series[0].values, sum = d.total[0], out = [];
  let turn = -Math.PI / 2;
  values.forEach((v, i) => {
    if (!v) return;
    const full = v === sum, end = turn + v / sum * Math.PI * 2 - (full ? 0.0001 : 0), big = end - turn > Math.PI ? 1 : 0;
    const p = (radius, a) => `${(cx + radius * Math.cos(a)).toFixed(2)} ${(cy + radius * Math.sin(a)).toFixed(2)}`;
    out.push(`<path class="rc-slice rc-hit" style="fill:var(--rc-${i + 1})" data-tip="${esc(`${d.labels[i]}\n${chartValue(v, d.unit)} (${chartShare(v, sum)})`)}" ` +
      `d="M${p(r, turn)}A${r} ${r} 0 ${big} 1 ${p(r, end)}L${p(hole, end)}A${hole} ${hole} 0 ${big} 0 ${p(hole, turn)}Z"/>`);
    turn = end;
  });
  out.push(chartText(cx, cy - 2, chartNumber(sum), 'text-anchor="middle" class="rc-big"') + chartText(cx, cy + 16, d.unit || "total", 'text-anchor="middle"'));
  return {height: size, body: out.join("")};
}
const chartShare = (v, sum) => `${chartNumber(Math.round(v / sum * 1000) / 10)}%`;

// The whole figure; "" when the block is no chart (the caller then shows the block itself).
function chartFigure(text, width = 560) {
  const d = chartData(text);
  if (!d) return "";
  const band = (width - 50) / d.labels.length, longest = Math.max(...d.labels.map((l) => l.length));
  const lies = d.type === "bar" && (longest > 12 || longest * 6.3 + 6 > band) && d.labels.length <= 24;
  const {height, body} = d.type === "pie" ? chartPie(d, width) : lies ? chartRows(d, width) : chartColumns(d, width);
  const swatch = (n) => `<i style="background:var(--rc-${n + 1})"></i>`;
  const legend = d.type === "pie"
    ? d.labels.map((l, n) => `<span>${swatch(n)}${esc(l)} <b>${chartShare(d.series[0].values[n], d.total[0])}</b></span>`)
    : d.series.length > 1 ? d.series.map((s, n) => `<span>${swatch(n)}${esc(s.name)}</span>`) : [];
  const cells = (row, tag) => `<tr>${row.map((c) => `<${tag}>${esc(c)}</${tag}>`).join("")}</tr>`;
  const table = `<table><thead>${cells(["", ...d.series.map((s) => s.name)], "th")}</thead><tbody>` +
    d.labels.map((l, i) => cells([l, ...d.series.map((s) => chartValue(s.values[i], d.unit))], "td")).join("") +
    (d.total ? cells(["Total", ...d.total.map((t) => chartValue(t, d.unit))], "th") : "") + "</tbody></table>";
  const total = d.total && d.type !== "pie" && d.series.length === 1 ? `<div class="rc-total">Total: ${esc(chartValue(d.total[0], d.unit))}</div>` : "";
  return `<figure class="rc"><figcaption><span>${esc(d.title || "Chart")}${d.unit && d.type !== "pie" ? ` <small>${esc(d.unit)}</small>` : ""}</span>` +
    `<button type="button" class="st-btn st-btn--icon" data-chart-save title="Save as a picture" aria-label="Save as a picture">${icon("download")}</button></figcaption>` +
    (legend.length ? `<div class="rc-legend">${legend.join("")}</div>` : "") +
    `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(d.title || "Chart")}">${body}</svg>${total}` +
    `<details><summary>Table</summary>${table}</details></figure>`;
}

// as wide as the answers are now: a phone gets larger letters that way, not a shrunken picture
function chartWidth() {
  const feed = $("code-mobile-messages");
  return Math.max(270, Math.min(640, (feed ? feed.clientWidth : 620) - 70));
}

// --- the page: what the pointer shows, and saving ---
if (typeof document !== "undefined" && document.addEventListener) {
  let tip = null;
  const show = (e) => {
    const hit = e.target.closest && e.target.closest("[data-tip]");
    if (!hit) { if (tip) tip.hidden = true; return; }
    if (!tip) { tip = document.createElement("div"); tip.className = "rc-tip"; document.body.appendChild(tip); }
    tip.textContent = hit.dataset.tip;
    tip.hidden = false;
    tip.style.left = `${Math.max(4, Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 8))}px`;
    tip.style.top = `${Math.max(8, e.clientY - tip.offsetHeight - 10)}px`;
  };
  document.addEventListener("pointermove", show, {passive: true});
  document.addEventListener("pointerdown", show, {passive: true});
  document.addEventListener("click", (e) => {
    const save = e.target.closest && e.target.closest("[data-chart-save]");
    if (save) saveFigure(save.closest("figure"));
  });
}

// The figure's SVG as a PNG, twice as large, on the page's own background and with its title.
async function saveFigure(figure) {
  const svg = figure.querySelector(":scope > svg, .rc-scroll svg"), copy = svg.cloneNode(true), box = svg.getBoundingClientRect();
  const from = [svg, ...svg.querySelectorAll("*")], to = [copy, ...copy.querySelectorAll("*")];
  from.forEach((el, n) => {                                    // the picture has no style sheet: every mark takes its look along
    const look = getComputedStyle(el);
    for (const key of ["fill", "stroke", "stroke-width", "font-size", "font-weight", "opacity", "stroke-linejoin", "stroke-linecap"]) to[n].style.setProperty(key, look.getPropertyValue(key));
    to[n].style.setProperty("font-family", "sans-serif");
  });
  copy.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  copy.setAttribute("width", box.width);
  copy.setAttribute("height", box.height);
  const title = figure.querySelector("figcaption span").textContent.trim() || "Chart", names = [...figure.querySelectorAll(".rc-legend span")];
  const picture = new Image();
  picture.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(copy));
  try {
    await picture.decode();
    const canvas = document.createElement("canvas"), g = canvas.getContext("2d"), top = names.length ? 66 : 42, look = getComputedStyle(figure);
    canvas.width = (box.width + 32) * 2;
    canvas.height = (box.height + top + 16) * 2;
    g.scale(2, 2);
    g.fillStyle = look.backgroundColor;
    g.fillRect(0, 0, canvas.width, canvas.height);
    g.fillStyle = look.color;
    g.font = "600 15px sans-serif";
    g.fillText(title, 16, 26);
    g.font = "12px sans-serif";
    let x = 16;
    for (const name of names) {
      const words = name.textContent;
      g.fillStyle = getComputedStyle(name.querySelector("i")).backgroundColor;
      g.fillRect(x, 42, 10, 10);
      g.fillStyle = look.color;
      g.fillText(words, x + 15, 51);
      x += g.measureText(words).width + 32;
    }
    g.drawImage(picture, 16, top, box.width, box.height);
    const link = document.createElement("a");
    link.download = (title.replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-|-$/g, "").slice(0, 60) || "chart") + ".png";
    link.href = canvas.toDataURL("image/png");
    link.click();
  } catch (e) {
    toast("error", "The picture could not be saved", e.message || String(e));
  }
}
