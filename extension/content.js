const OBSERVE_DEBOUNCE_MS = 2000;
const MAX_TEXT_LENGTH = 10000;
let lastHash = "";
let observeTimer = 0;
let nudgeLock = false;

function visibleText() {
  const readabilityText = readableText();
  if (readabilityText) return readabilityText;
  const article = document.querySelector("article");
  const source = article && article.innerText ? article.innerText : document.body ? document.body.innerText : "";
  return String(source || "").replace(/\s+/g, " ").trim().slice(0, MAX_TEXT_LENGTH);
}

function readableText() {
  if (typeof Readability !== "function" || !document.documentElement) return "";
  const clone = document.cloneNode(true);
  const article = new Readability(clone).parse();
  const text = article && article.textContent ? article.textContent : "";
  return String(text || "").replace(/\s+/g, " ").trim().slice(0, MAX_TEXT_LENGTH);
}

function dwellWeight() {
  const height = Math.max(document.documentElement.scrollHeight || 0, document.body ? document.body.scrollHeight : 0, 1);
  const viewport = Math.max(window.innerHeight || 0, 1);
  return Math.max(0, Math.min(1, viewport / height));
}

function hashText(value) {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash += (hash << 1) + (hash << 4) + (hash << 7) + (hash << 8) + (hash << 24);
  }
  return String(hash >>> 0);
}

function observationPayload() {
  return {
    url: window.location.href,
    title: document.title || "",
    text: visibleText(),
    timestamp_utc: new Date().toISOString(),
    dwell_weight: dwellWeight(),
    register: "web"
  };
}

function scheduleObservation() {
  window.clearTimeout(observeTimer);
  observeTimer = window.setTimeout(sendObservation, OBSERVE_DEBOUNCE_MS);
}

function sendObservation() {
  const payload = observationPayload();
  if (!payload.text) return;
  const digest = hashText(`${payload.url}\n${payload.title}\n${payload.text}`);
  if (digest === lastHash) return;
  lastHash = digest;
  chrome.runtime.sendMessage({ type: "APOPHENIA_OBSERVATION", payload });
}

function activeElementBlocksNudge() {
  const el = document.activeElement;
  const tag = el ? el.tagName : "";
  return ["INPUT", "TEXTAREA", "SELECT"].includes(tag) || Boolean(el && el.hasAttribute("contenteditable"));
}

chrome.runtime.onMessage.addListener(message => {
  if (!message || message.type !== "NUDGE") return;
  if (activeElementBlocksNudge() || nudgeLock || !document.body) return;
  nudgeLock = true;
  document.body.style.transition = "transform 200ms ease-out";
  document.body.style.transform = "translateY(4px)";
  window.setTimeout(() => {
    document.body.style.transform = "";
    window.setTimeout(() => {
      document.body.style.transition = "";
      nudgeLock = false;
    }, 210);
  }, 600);
});

scheduleObservation();
if (document.documentElement) {
  new MutationObserver(scheduleObservation).observe(document.documentElement, { childList: true, subtree: true });
}
window.addEventListener("scroll", scheduleObservation, { passive: true });
