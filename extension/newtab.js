const dot = document.getElementById("status-dot");
const text = document.getElementById("status-text");
const diagram = document.getElementById("diagram");
const SVG_NS = "http://www.w3.org/2000/svg";
const CURRENT_RENDERER = "network-v3";
let refreshAttempted = false;

chrome.runtime.sendMessage({ type: "APOPHENIA_STATUS" }, response => {
  if (chrome.runtime.lastError || !response || !response.ok) {
    dot.className = "blocked";
    text.textContent = "Offline";
    return;
  }
  dot.className = "ready";
  text.textContent = "Ready";
  loadDiagram();
});

function setDiagramState(message) {
  diagram.className = message ? "empty" : "";
  diagram.textContent = message || "";
}

function copySafeAttributes(source, target) {
  Array.from(source.attributes).forEach(attr => {
    const name = attr.name.toLowerCase();
    const localName = attr.localName.toLowerCase();
    const value = attr.value;
    if (name.startsWith("on") || localName.startsWith("on") || name === "xmlns" || name.startsWith("xmlns:")) return;
    if (localName === "href") {
      if (!value.startsWith("#")) return;
      target.setAttribute("href", value);
      return;
    }
    target.setAttribute(attr.localName, value);
  });
}

function cleanSvgNode(source) {
  if (source.nodeType === Node.TEXT_NODE) {
    return document.createTextNode(source.nodeValue || "");
  }
  if (source.nodeType !== Node.ELEMENT_NODE) return null;
  const tag = source.localName.toLowerCase();
  if (tag === "script" || tag === "foreignobject") return null;
  const target = document.createElementNS(SVG_NS, tag);
  copySafeAttributes(source, target);
  source.childNodes.forEach(child => {
    const cleaned = cleanSvgNode(child);
    if (cleaned) target.appendChild(cleaned);
  });
  return target;
}

function sanitizeSvg(svgString) {
  const parser = new DOMParser();
  const doc = parser.parseFromString(svgString, "image/svg+xml");
  const root = doc.documentElement;
  if (!root || root.localName.toLowerCase() === "parsererror" || root.localName.toLowerCase() !== "svg") return null;
  return cleanSvgNode(root);
}

function isCurrentDiagram(svg) {
  return svg.getAttribute("data-apophenia-renderer") === CURRENT_RENDERER;
}

function regenerateDiagram() {
  chrome.runtime.sendMessage({ type: "APOPHENIA_GENERATE_DIAGRAM" }, response => {
    if (chrome.runtime.lastError || !response || !response.ok) {
      return;
    }
    loadDiagram();
  });
}

function loadDiagram() {
  chrome.runtime.sendMessage({ type: "APOPHENIA_TODAY_DIAGRAM" }, response => {
    if (chrome.runtime.lastError || !response || !response.ok || !response.payload || !response.payload.svg) {
      setDiagramState("No diagram yet");
      return;
    }
    const sanitized = sanitizeSvg(response.payload.svg);
    if (!sanitized) {
      setDiagramState("Diagram unavailable");
      return;
    }
    diagram.className = "";
    diagram.replaceChildren(sanitized);
    if (!isCurrentDiagram(sanitized) && !refreshAttempted) {
      refreshAttempted = true;
      regenerateDiagram();
    }
  });
}
