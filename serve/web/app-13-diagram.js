// serve/web/app-13-diagram.js - part of the web app (see app-01-util.js): flow charts and other diagrams in Ray's answers.
// Ray writes them as text in a ```mermaid block; Mermaid (mermaid.min.js 11.17.2, MIT, mermaid.LICENSE.txt) draws them.  It is
// 3.6 MB, so it is loaded with the first diagram only, from this server.  When a diagram has an error, a small repair is
// tried, and after that the text itself is shown.
// A classic script, loaded in order by index.html; it shares its globals with the others.
"use strict";

const MERMAID_URL = "web/mermaid.min.js?v=11.17.2";
const diagrams = new Map();          // "<theme> <text>" -> {id, svg} (svg: null while it is drawn, "" when it cannot be)
let diagramCount = 0, mermaidReady = null, diagramQueue = Promise.resolve();

const diagramTheme = () => (document.documentElement.dataset.theme === "light" ? "light" : "dark");
// the page's own colours and letters
function diagramLook(theme) {
  const look = getComputedStyle(document.documentElement), of = (name) => look.getPropertyValue(name).trim();
  return {darkMode: theme === "dark", fontFamily: of("--st-font") || "sans-serif", fontSize: "14px", background: of("--st-surface"), mainBkg: of("--st-surface-2"),
    primaryColor: of("--st-surface-2"), primaryTextColor: of("--st-ink"), primaryBorderColor: of("--rc-1"), lineColor: of("--st-ink-muted"), textColor: of("--st-ink"),
    secondaryColor: of("--st-surface-2"), tertiaryColor: of("--st-surface"), edgeLabelBackground: of("--st-surface"), noteBkgColor: of("--st-surface-2"), noteTextColor: of("--st-ink"),
    noteBorderColor: of("--st-line")};
}

// Errors Ray's model really makes: "G | Yes | H" (the arrow is missing), and brackets or quotes inside an unquoted label.
function repairDiagram(text) {
  return text.split("\n").map((line) => line
    .replace(/^(\s*[\w-]+(?:[[({].*?[\])}])?)\s*\|\s*([^|]+?)\s*\|\s*([\w-]+)/, "$1 -->|$2| $3")
    .replace(/\[([^\]["]*[(){}][^\]["]*)\]/g, (all, label) => (/^[(/\\]/.test(label) ? all : `["${label}"]`))
    .replace(/\|([^|"]*[(){}[\]][^|"]*)\|/g, '|"$1"|')).join("\n");
}

// Mermaid runs in its strict mode already; nothing that loads or runs something may be in the picture all the same.
function cleanDiagram(svg) {
  const doc = new DOMParser().parseFromString(svg, "image/svg+xml"), root = doc.documentElement;
  if (root.localName !== "svg" || doc.querySelector("parsererror")) return "";
  for (const el of [...root.querySelectorAll("*")]) {
    if (/^(script|iframe|object|embed|img|image|audio|video|link)$/i.test(el.localName)) { el.remove(); continue; }
    for (const a of [...el.attributes]) {
      if (/^on/i.test(a.name) || /(^|:)href$/i.test(a.name) && !a.value.startsWith("#") || /^src$/i.test(a.name)) el.removeAttribute(a.name);
    }
  }
  return new XMLSerializer().serializeToString(root);
}

function loadMermaid() {
  mermaidReady ??= new Promise((done, failed) => {
    const script = document.createElement("script");
    script.src = MERMAID_URL;
    script.onload = () => done(window.mermaid);
    script.onerror = () => { mermaidReady = null; failed(new Error("mermaid.min.js did not load")); };
    document.head.appendChild(script);
  });
  return mermaidReady;
}

async function drawDiagram(text, theme, id) {
  const mermaid = await loadMermaid();
  mermaid.initialize({startOnLoad: false, theme: "base", themeVariables: diagramLook(theme), securityLevel: "strict", suppressErrorRendering: true, htmlLabels: false, flowchart: {htmlLabels: false}});
  for (const source of new Set([text, repairDiagram(text)])) {
    try {
      const {svg} = await mermaid.render(`rc-mermaid-${id}`, source);
      const clean = cleanDiagram(svg);
      if (clean) return clean;
    } catch (e) {
      const left = document.getElementById(`drc-mermaid-${id}`);      // Mermaid leaves its workbench behind
      if (left) left.remove();
    }
  }
  return "";
}

const diagramFrame = (svg) => `<figcaption><span>Diagram</span><span><button type="button" class="st-btn st-btn--icon" data-diagram-large title="Larger" aria-label="Larger">⤢</button>` +
  `<button type="button" class="st-btn st-btn--icon" data-chart-save title="Save as a picture" aria-label="Save as a picture">${icon("download")}</button></span></figcaption><div class="rc-scroll">${svg}</div>`;

// The figure for a diagram's text.  The first time it is a note; the picture takes its place when it is drawn.
function diagramFigure(text) {
  const theme = diagramTheme(), key = `${theme} ${text}`;
  let d = diagrams.get(key);
  if (!d) {
    if (diagrams.size > 100) diagrams.clear();
    d = {id: ++diagramCount, svg: null};
    diagrams.set(key, d);
    diagramQueue = diagramQueue.then(() => drawDiagram(text, theme, d.id)).catch((e) => { console.warn("Diagram:", e); return ""; }).then((svg) => {
      d.svg = svg;
      for (const el of document.querySelectorAll(`[data-diagram="${d.id}"]`)) el.outerHTML = diagramFigure(text);
    });
  }
  if (d.svg === "") return codeBlock("mermaid (not drawn: it has an error)", text);
  return `<figure class="rc" data-diagram="${d.id}" data-source="${esc(text)}">${d.svg ? diagramFrame(d.svg) : "Drawing a diagram…"}</figure>`;
}

if (typeof document !== "undefined" && document.addEventListener) {
  document.addEventListener("click", (e) => {
    const large = e.target.closest && e.target.closest("[data-diagram-large]");
    if (large) large.closest("figure").classList.toggle("rc--large");
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") for (const el of document.querySelectorAll(".rc--large")) el.classList.remove("rc--large");
  });
  // light or dark: the pictures have their colours inside, so they are drawn again
  if (typeof MutationObserver !== "undefined" && document.documentElement) {
    new MutationObserver(() => {
      for (const el of document.querySelectorAll("figure[data-diagram]")) el.outerHTML = diagramFigure(el.dataset.source);
    }).observe(document.documentElement, {attributes: true, attributeFilter: ["data-theme"]});
  }
}
