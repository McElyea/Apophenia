const dot = document.getElementById("status-dot");
const text = document.getElementById("status-text");
const diagram = document.getElementById("diagram");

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

function sanitizeSvg(svgString) {
  const parser = new DOMParser();
  const doc = parser.parseFromString(svgString, "image/svg+xml");
  const root = doc.documentElement;
  if (!root || root.nodeName.toLowerCase() === "parsererror") return "";
  const toRemove = [];
  root.querySelectorAll("*").forEach(el => {
    const tag = el.tagName.toLowerCase();
    if (tag === "script" || tag === "foreignobject") {
      toRemove.push(el);
      return;
    }
    Array.from(el.attributes).forEach(attr => {
      if (attr.name.toLowerCase().startsWith("on")) {
        el.removeAttribute(attr.name);
      } else if (attr.localName === "href" && !attr.value.startsWith("#")) {
        el.removeAttribute(attr.name);
      }
    });
  });
  toRemove.forEach(el => el.remove());
  return new XMLSerializer().serializeToString(root);
}

function loadDiagram() {
  chrome.runtime.sendMessage({ type: "APOPHENIA_TODAY_DIAGRAM" }, response => {
    if (chrome.runtime.lastError || !response || !response.ok || !response.payload || !response.payload.svg) {
      diagram.textContent = "";
      return;
    }
    const sanitized = sanitizeSvg(response.payload.svg);
    diagram.innerHTML = sanitized;
  });
}
