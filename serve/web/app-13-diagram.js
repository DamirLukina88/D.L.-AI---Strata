// serve/web/app-13-diagram.js - part of the web app (see app-01-util.js): flow charts and other diagrams in Ray's answers.
// Ray writes them as text in a ```mermaid block; Mermaid (mermaid.min.js 11.17.2, MIT, mermaid.LICENSE.txt) draws them.  It is
// 3.6 MB, so it is loaded with the first diagram only, from this server.  When a diagram has an error, a small repair is
// tried, and after that the text itself is shown.
// The text comes from the model, and the model may have read it on a web page: it must not run anything, and it must not
// load anything from another address, because the address could carry away what Ray knows.  Three things see to that:
// ownDiagram, wantsPicture and cleanDiagram below, and the Content-Security-Policy that serve/server.py sends with the page.
// A classic script, loaded in order by index.html; it shares its globals with the others (redrawFigure: app-12-chart.js).
"use strict";

const MERMAID_URL = "web/mermaid.min.js?v=11.17.2";
// "<theme> <text>" -> {id, text, svg, why}; svg is null while it is drawn, and "" when it cannot be: why says the reason
const diagrams = new Map();
let diagramCount = 0, diagramPlaces = 0, mermaidReady = null, diagramQueue = Promise.resolve();

const diagramTheme = () => (document.documentElement.dataset.theme === "light" ? "light" : "dark");
// the page's own colours and letters
function diagramLook(theme) {
  const look = getComputedStyle(document.documentElement), of = (name) => look.getPropertyValue(name).trim();
  return {darkMode: theme === "dark", fontFamily: of("--st-font") || "sans-serif", fontSize: "14px", background: of("--st-surface"), mainBkg: of("--st-surface-2"),
    primaryColor: of("--st-surface-2"), primaryTextColor: of("--st-ink"), primaryBorderColor: of("--rc-1"), lineColor: of("--st-ink-muted"), textColor: of("--st-ink"),
    secondaryColor: of("--st-surface-2"), tertiaryColor: of("--st-surface"), edgeLabelBackground: of("--st-surface"), noteBkgColor: of("--st-surface-2"), noteTextColor: of("--st-ink"),
    noteBorderColor: of("--st-line")};
}

// The diagram without settings of its own (they can hold style sheets and HTML): only a title may stand above it.
const plainStyle = (style) => !/\\|(?<!\b(?:rgb|hsl)a?)\(/i.test(style);
function ownDiagram(text) {
  const own = text.replace(/%%\{[\s\S]*?(\}%%|$)/g, "").replace(/^\s*---[ \t]*\n([\s\S]*?)\n---[ \t]*(\n|$)/, (all, head) => {
    const title = head.match(/^title:[ \t]*[^\s{[&*!|>].*$/m);
    return title ? `---\n${title[0]}\n---\n` : "";
  }).replace(/(^|;)[ \t]*(?:style|classDef|linkStyle)\b.*$/gim, (line, start) => (plainStyle(line) ? line : start)).trim();
  return diagramKind(own) === "sequencediagram" ? own.replace(/^[ \t]*rect\b.*$/gim, (line) => (plainStyle(line) ? line : "rect transparent")) : own;
}
// A picture from another address: "img" in the data of a box (A@{ img: "https://..." }), also in another spelling ("\x69mg")
const wantsPicture = (text) => /@\{/.test(text) && (/\bimg["']?\s*:/i.test(text) || [...text.matchAll(/"([^"\n]*)"\s*:/g)].some((m) => m[1].includes("\\")));
const LABEL_RULES = {FORBID_TAGS: ["style", "img", "image", "feimage", "picture", "source", "track", "audio", "video", "input"], FORBID_ATTR: ["style", "src", "srcset", "poster", "background"]};
// its first word: flowchart, sequenceDiagram, ...
const diagramKind = (text) => (text.replace(/^---\n[\s\S]*?\n---\n/, "").replace(/^[ \t]*%%.*$/gm, "").trim().match(/^[\w-]+/) || [""])[0].toLowerCase();

// Errors Ray's model really makes: "G | Yes | H" (the arrow is missing), and brackets or quotes inside an unquoted label.
function repairDiagram(text) {
  return text.split("\n").map((line) => line
    .replace(/^(\s*[\w-]+(?:[[({].*?[\])}])?)\s*\|\s*([^|]+?)\s*\|\s*([\w-]+)/, "$1 -->|$2| $3")
    .replace(/\[([^\]["]*[(){}][^\]["]*)\]/g, (all, label) => (/^[(/\\]/.test(label) ? all : `["${label}"]`))
    .replace(/\|([^|"]*[(){}[\]][^|"]*)\|/g, '|"$1"|')).join("\n");
}

// Mermaid runs in its strict mode already; nothing that loads or runs something may be in the picture all the same.
// It also gets its own size along (--w, and --r: width by height) and how small it may become (--s), from which app.css
// works out how large it is shown.
const withoutAddresses = (css) => css.replace(/@import[^;]*;?/gi, "").replace(/url\((?!\s*["']?#)[^)]*\)?/gi, "none");
function cleanDiagram(svg, smallest) {
  const doc = new DOMParser().parseFromString(svg, "image/svg+xml"), root = doc.documentElement;
  const [, , wide, high] = (root.getAttribute("viewBox") || "").split(/[\s,]+/).map(Number);
  if (root.localName !== "svg" || doc.querySelector("parsererror") || !(wide > 0 && high > 0)) return "";
  for (const el of [root, ...root.querySelectorAll("*")]) {
    if (/^(script|iframe|object|embed|img|image|feimage|audio|video|link|meta|base|foreignobject|set|animate\w*)$/i.test(el.localName)) { el.remove(); continue; }
    if (el.localName === "style") el.textContent = withoutAddresses(el.textContent);
    for (const a of [...el.attributes]) {
      const value = withoutAddresses(a.value);
      if (/^on/i.test(a.name) || /^src(set)?$/i.test(a.name) || (/(^|:)href$/i.test(a.name) && !a.value.startsWith("#"))) el.removeAttribute(a.name);
      else if (value !== a.value) a.value = value;
    }
  }
  root.removeAttribute("width");
  root.removeAttribute("height");
  root.setAttribute("style", `--w:${Math.ceil(wide)}px;--r:${(wide / high).toFixed(4)};--s:${smallest}`);
  return new XMLSerializer().serializeToString(root);
}

function loadMermaid() {
  mermaidReady ??= new Promise((done, failed) => {
    const script = document.createElement("script"), fail = () => { mermaidReady = null; script.remove(); failed(new Error("Mermaid did not load")); };
    script.src = MERMAID_URL;
    script.onload = () => (window.mermaid ? done(window.mermaid) : fail());
    script.onerror = fail;
    document.head.appendChild(script);
  });
  return mermaidReady;
}

// A drawing that does not come to an end would keep the page at "Drawing a diagram…" for good.
const inTime = (work) => Promise.race([work, new Promise((_, no) => setTimeout(() => no(new Error("it takes too long")), 20000))]);

// Fills d.svg.  It stays null when the theme changed while the diagram waited: these colours are not wanted any more.
async function drawDiagram(d, theme) {
  const source = ownDiagram(d.text), plain = /^(flowchart|graph|sequencediagram|statediagram|classdiagram|erdiagram)/.test(diagramKind(source));
  if (wantsPicture(source)) { d.svg = ""; d.why = "it wants to load a picture"; return; }
  let mermaid;
  try { mermaid = await loadMermaid(); } catch (e) { d.svg = ""; d.why = `${e.message}, reload the page to try again`; d.again = Date.now() + 10000; return; }
  if (diagramTheme() !== theme) return;
  const look = diagramLook(theme);
  mermaid.initialize({
    startOnLoad: false, securityLevel: "strict", suppressErrorRendering: true, dompurifyConfig: LABEL_RULES, htmlLabels: false, flowchart: {htmlLabels: false}, gantt: {useWidth: 640}, fontFamily: look.fontFamily,
    sequence: {width: 110, actorMargin: 30, diagramMarginX: 8, actorFontSize: 14, messageFontSize: 14, noteFontSize: 14},        // narrower than usual, for a phone
    // the page's colours fit boxes and arrows; a pie, a mind map or a time line needs the many colours of Mermaid's own themes
    ...(plain ? {theme: "base", themeVariables: look} : {theme: theme === "light" ? "default" : "dark"}),
    secure: ["theme", "themeVariables", "themeCSS", "fontFamily", "altFontFamily", "htmlLabels", "flowchart", "dompurifyConfig"],     // no diagram may change these (beside Mermaid's own list)
  });
  for (const text of new Set([source, repairDiagram(source)])) {
    try {
      const {svg} = await inTime(mermaid.render(`rc-mermaid-${d.id}`, text)), clean = cleanDiagram(svg, plain ? 0.6 : 0.5);
      if (clean) { d.svg = clean; return; }          // d.svg stays null until it is decided: the page may ask for it meanwhile
    } catch (e) {
      const left = document.getElementById(`drc-mermaid-${d.id}`);      // Mermaid leaves its workbench behind
      if (left) left.remove();
      if (e.message === "it takes too long") { d.svg = ""; d.why = e.message; return; }
    }
  }
  d.svg = "";
  d.why = "it has an error";
}

const diagramSign = (path) => `<svg class="st-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
const DIAGRAM_LARGER = diagramSign("M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3m0 18h3a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 2h3");
const DIAGRAM_CLOSE = diagramSign("M6 6l12 12M18 6L6 18");

function diagramHtml(d) {
  if (d.svg === "") return codeBlock(`Diagram, not drawn: ${d.why}`, d.text);
  const figure = (inside) => `<figure class="rc" data-diagram="${d.id}" data-source="${esc(d.text)}">${inside}<pre class="rc-text">${esc("```mermaid\n" + d.text + "\n```")}</pre></figure>`;
  if (d.svg === null) return figure("<span>Drawing a diagram…</span>");
  // the same diagram twice on a page: each has its own names inside, or one would use the arrow heads of the other
  const svg = d.svg.replaceAll(`rc-mermaid-${d.id}`, `rc-mermaid-${d.id}-${++diagramPlaces}`);
  return figure(`<figcaption><span>Diagram</span><span><button type="button" class="st-btn st-btn--icon" data-diagram-large title="Larger" aria-label="Larger">${DIAGRAM_LARGER}</button>` +
    `<button type="button" class="st-btn st-btn--icon" data-chart-save title="Save as a picture" aria-label="Save as a picture">${icon("download")}</button></span></figcaption><div class="rc-scroll">${svg}</div>`);
}

// The figure for a diagram's text.  The first time it is a note; the picture takes its place when it is drawn.
function diagramFigure(text) {
  const theme = diagramTheme(), key = `${theme} ${text}`;
  let d = diagrams.get(key);
  if (!d || (d.again && Date.now() > d.again)) {
    if (diagrams.size >= 100) for (const [old, x] of diagrams) if (x.svg !== null) { diagrams.delete(old); break; }      // the oldest that is done
    d = {id: ++diagramCount, text, svg: null, why: ""};
    const drawn = d;
    diagrams.set(key, drawn);
    diagramQueue = diagramQueue.then(() => drawDiagram(drawn, theme)).catch((e) => { drawn.svg = ""; drawn.why = e.message || String(e); }).then(() => {
      if (drawn.svg === null) { diagrams.delete(key); return; }
      for (const el of document.querySelectorAll(`figure[data-diagram="${drawn.id}"]`)) redrawFigure(el, diagramHtml(drawn));
    });
  }
  return diagramHtml(d);
}

// One diagram over the whole page, in its own size or larger; what does not fit is reached by moving it.
function enlargeDiagram(figure, on) {
  if (on) for (const el of document.querySelectorAll(".rc--large")) enlargeDiagram(el, false);
  const button = figure.querySelector("[data-diagram-large]");
  figure.classList.toggle("rc--large", on);
  button.title = on ? "Close" : "Larger";
  button.setAttribute("aria-label", button.title);
  button.innerHTML = on ? DIAGRAM_CLOSE : DIAGRAM_LARGER;
}

if (typeof document !== "undefined" && document.addEventListener) {
  document.addEventListener("click", (e) => {
    const large = e.target.closest && e.target.closest("[data-diagram-large]");
    if (large) enlargeDiagram(large.closest("figure"), !large.closest(".rc--large"));
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") for (const el of document.querySelectorAll(".rc--large")) enlargeDiagram(el, false);
  });
  // light or dark: the pictures have their colours inside, so they are drawn again
  if (typeof MutationObserver !== "undefined" && document.documentElement) {
    new MutationObserver(() => {
      for (const el of document.querySelectorAll("figure[data-diagram]")) redrawFigure(el, diagramFigure(el.dataset.source));
    }).observe(document.documentElement, {attributes: true, attributeFilter: ["data-theme"]});
  }
}
