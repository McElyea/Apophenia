const DEFAULT_BFF_BASE_URL = "http://127.0.0.1:8090";
const TOKEN_KEY = "apophenia.token";
const CONFIG_KEY = "apophenia.config";
const BFF_BASE_URL_KEY = "apophenia.bffBaseUrl";
const DAILY_JOB_ALARM = "apophenia.daily_job";
const RETENTION_PURGE_ALARM = "apophenia.retention_purge";
const NUDGE_THROTTLE_KEY = "apophenia.nudge.lastFiredAt";

async function storageGet(key, fallback = undefined) {
  const values = await chrome.storage.local.get(key);
  return Object.prototype.hasOwnProperty.call(values, key) ? values[key] : fallback;
}

async function bffBaseUrl() {
  const configured = await storageGet(BFF_BASE_URL_KEY, DEFAULT_BFF_BASE_URL);
  return String(configured || DEFAULT_BFF_BASE_URL).replace(/\/+$/, "");
}

async function fetchJson(path, options = {}) {
  const baseUrl = await bffBaseUrl();
  const response = await fetch(`${baseUrl}${path}`, options);
  if (!response.ok) {
    throw new Error(`BFF request failed: ${response.status}`);
  }
  return response.json();
}

async function fetchConfig(token) {
  return fetchJson("/config", {
    headers: { "X-Apophenia-Token": token }
  });
}

async function authenticatedFetchJson(path, payload, token) {
  return fetchJson(path, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Apophenia-Token": token
    },
    body: JSON.stringify(payload)
  });
}

async function authenticatedGetText(path, token) {
  const baseUrl = await bffBaseUrl();
  const response = await fetch(`${baseUrl}${path}`, {
    headers: { "X-Apophenia-Token": token }
  });
  if (response.status === 404) return "";
  if (!response.ok) {
    throw new Error(`BFF request failed: ${response.status}`);
  }
  return response.text();
}

async function bootstrap() {
  const bootstrapPayload = await fetchJson("/bootstrap/token");
  const token = String(bootstrapPayload.token || "");
  if (!token) {
    throw new Error("BFF bootstrap returned no token.");
  }
  const config = await fetchConfig(token);
  await chrome.storage.local.set({
    [TOKEN_KEY]: token,
    [CONFIG_KEY]: config
  });
  await registerAlarms();
  return { ok: true };
}

async function token() {
  let stored = await storageGet(TOKEN_KEY, "");
  if (stored) return stored;
  await bootstrap();
  return storageGet(TOKEN_KEY, "");
}

function localDateKey(date = new Date()) {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

async function observe(payload, sender) {
  const config = await storageGet(CONFIG_KEY, {});
  const maxCount = Number(config && config.memory && config.memory.max_observations_per_day) || 50;
  const countKey = `obs.count.${localDateKey()}`;
  const currentCount = Number(await storageGet(countKey, 0)) || 0;
  if (currentCount >= maxCount) {
    return { ok: true, stored: false, reason: "cap_reached", nudge: false };
  }
  let currentToken = await token();
  let response;
  try {
    response = await authenticatedFetchJson("/observe", payload, currentToken);
  } catch (error) {
    await bootstrap();
    currentToken = await token();
    response = await authenticatedFetchJson("/observe", payload, currentToken);
  }
  if (response.stored) {
    await chrome.storage.local.set({ [countKey]: currentCount + 1 });
  }
  if (response.nudge) {
    await maybeNudge(sender, config);
  }
  return { ok: true, ...response };
}

async function todayDiagram() {
  let currentToken = await token();
  try {
    return { svg: await authenticatedGetText("/diagram/today", currentToken) };
  } catch (error) {
    await bootstrap();
    currentToken = await token();
    return { svg: await authenticatedGetText("/diagram/today", currentToken) };
  }
}

async function generateDiagram() {
  let currentToken = await token();
  try {
    return await authenticatedFetchJson("/diagram/generate", {}, currentToken);
  } catch (error) {
    await bootstrap();
    currentToken = await token();
    return authenticatedFetchJson("/diagram/generate", {}, currentToken);
  }
}

async function maybeNudge(sender, config) {
  const tabId = sender && sender.tab && sender.tab.id;
  if (typeof tabId !== "number") return;
  const nudge = (config && config.nudge) || {};
  if (nudge.enabled === false) return;
  const intervalMs = (Number(nudge.min_interval_seconds) || 300) * 1000;
  const now = Date.now();
  const last = Number(await storageGet(NUDGE_THROTTLE_KEY, 0)) || 0;
  if (now - last < intervalMs) return;
  await chrome.storage.local.set({ [NUDGE_THROTTLE_KEY]: now });
  await chrome.tabs.sendMessage(tabId, { type: "NUDGE" });
}

async function registerAlarms() {
  await chrome.alarms.create(DAILY_JOB_ALARM, { periodInMinutes: 60 });
  await chrome.alarms.create(RETENTION_PURGE_ALARM, { periodInMinutes: 1440 });
}

async function purgeOldObservationCounts() {
  const values = await chrome.storage.local.get(null);
  const cutoff = new Date();
  cutoff.setDate(cutoff.getDate() - 7);
  const removeKeys = [];
  for (const key of Object.keys(values)) {
    if (!key.startsWith("obs.count.")) continue;
    const dateText = key.slice("obs.count.".length);
    const parsed = new Date(`${dateText}T00:00:00`);
    if (!Number.isNaN(parsed.getTime()) && parsed < cutoff) {
      removeKeys.push(key);
    }
  }
  if (removeKeys.length) {
    await chrome.storage.local.remove(removeKeys);
  }
}

async function status() {
  let token = await storageGet(TOKEN_KEY, "");
  if (!token) {
    await bootstrap();
    token = await storageGet(TOKEN_KEY, "");
  }
  return fetchJson("/status", {
    headers: { "X-Apophenia-Token": token }
  });
}

function openApopheniaTab() {
  return chrome.tabs.create({ url: chrome.runtime.getURL("newtab.html") });
}

chrome.runtime.onInstalled.addListener(() => {
  bootstrap().catch(error => console.error("apophenia bootstrap failed", error));
});

chrome.runtime.onStartup.addListener(() => {
  bootstrap().catch(error => console.error("apophenia bootstrap failed", error));
});

chrome.action.onClicked.addListener(() => {
  openApopheniaTab().catch(error => console.error("apophenia tab open failed", error));
});

chrome.alarms.onAlarm.addListener(alarm => {
  if (alarm.name === DAILY_JOB_ALARM) {
    generateDiagram().catch(error => console.error("apophenia daily diagram failed", error));
  } else if (alarm.name === RETENTION_PURGE_ALARM) {
    purgeOldObservationCounts().catch(error => console.error("apophenia retention purge failed", error));
  }
});

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || !["APOPHENIA_STATUS", "APOPHENIA_OBSERVATION", "APOPHENIA_TODAY_DIAGRAM", "APOPHENIA_GENERATE_DIAGRAM"].includes(message.type)) {
    return false;
  }
  let action;
  if (message.type === "APOPHENIA_STATUS") {
    action = status();
  } else if (message.type === "APOPHENIA_TODAY_DIAGRAM") {
    action = todayDiagram();
  } else if (message.type === "APOPHENIA_GENERATE_DIAGRAM") {
    action = generateDiagram();
  } else {
    action = observe(message.payload || {}, _sender);
  }
  action
    .then(payload => sendResponse({ ok: true, payload }))
    .catch(error => sendResponse({ ok: false, error: String(error && error.message ? error.message : error) }));
  return true;
});
