const AGENT_URL = "http://127.0.0.1:7834";

// Which browser process this extension instance is running in. Filled in by
// build_extension.py at build time to match Tracker.py's KNOWN_BROWSERS
// (e.g. "chrome.exe", "msedge.exe", "brave.exe"). Can't be detected reliably
// at runtime because Brave's user agent deliberately mimics Chrome's.
const BROWSER_PROCESS = "__BROWSER_PROCESS__";

// Heartbeat: every 30s (the shortest alarm Chrome allows) the active tab is reported even if
// nothing changed. Lets the tracker notice a silent (removed/disabled) extension, and re-checks
// a page that was open before work mode started.
const HEARTBEAT_ALARM = "heartbeat";
const HEARTBEAT_MINUTES = 0.5;

// Per-tab last reported URL (without its #fragment), so repeats aren't re-posted. Every other URL
// change is: work mode allows single YouTube videos/playlists and parts of sites, so the tracker
// needs the full address, not just the domain. (The tracker still logs time per domain.)
const tabUrls = {};

function withoutHash(url) {
  const i = url.indexOf("#");
  return i === -1 ? url : url.slice(0, i);
}

// The page blocked sites get redirected to. Tracker.py treats it like a blank tab.
const BLOCKED_PAGE = chrome.runtime.getURL("blocked.html");

// Reports the URL to the tracker. The tracker answers {"blocked": true, "reason": ..., "title",
// "detail"} if the site is in the blocked-content file, not allowed by work mode, or YouTube's
// morning time is used up (neither list ever lives in this extension), and the tab is sent to
// BLOCKED_PAGE. If the tracker isn't running, nothing is blocked -- errors are swallowed.
async function postUrl(url, tabId, kind) {
  let incognitoAllowed = null;
  try {
    incognitoAllowed = await chrome.extension.isAllowedIncognitoAccess();
  } catch {}
  fetch(AGENT_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      url,
      browser: BROWSER_PROCESS,
      kind,
      incognito_allowed: incognitoAllowed,
    }),
  })
    .then((res) => res.json())
    .then((data) => {
      if (data && data.blocked && tabId !== undefined && !url.startsWith(BLOCKED_PAGE)) {
        const params = new URLSearchParams({ reason: data.reason || "blocked" });
        if (data.reason === "work_mode") params.set("url", url); // helps build the allow list
        if (data.title) params.set("title", data.title); // the tracker's own text (e.g. the YouTube limit)
        if (data.detail) params.set("detail", data.detail);
        chrome.tabs.update(tabId, { url: `${BLOCKED_PAGE}?${params}` }).catch(() => {});
      }
    })
    .catch(() => {});
}

function report(tab, kind) {
  if (!tab || !tab.url) return;
  tabUrls[tab.id] = withoutHash(tab.url);
  postUrl(tab.url, tab.id, kind);
}

// 1. Tab becomes active (user switches tabs)
chrome.tabs.onActivated.addListener(async (activeInfo) => {
  try {
    report(await chrome.tabs.get(activeInfo.tabId), "nav");
  } catch {}
});

// 2. Tab URL changes (navigation within the same tab, including single-page-app navigation
//    like YouTube video -> video). Only the active tab; a background tab is checked when it's
//    switched to.
chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (!changeInfo.url || !tab.active) return;
  if (withoutHash(changeInfo.url) === tabUrls[tabId]) return;
  report({ id: tabId, url: changeInfo.url }, "nav");
});

// 3. Window focus changes (user switches browser windows)
chrome.windows.onFocusChanged.addListener(async (windowId) => {
  if (windowId === chrome.windows.WINDOW_ID_NONE) return;
  try {
    const [tab] = await chrome.tabs.query({ active: true, windowId });
    report(tab, "nav");
  } catch {}
});

// 4. Heartbeat: the active tab of the last focused window
async function heartbeat() {
  try {
    const win = await chrome.windows.getLastFocused({ windowTypes: ["normal", "popup"] });
    const [tab] = await chrome.tabs.query({ active: true, windowId: win.id });
    if (tab && tab.url) {
      postUrl(tab.url, tab.id, "heartbeat");
      return;
    }
  } catch {}
  postUrl("", undefined, "heartbeat"); // no window: still say the extension is alive
}

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === HEARTBEAT_ALARM) heartbeat();
});

async function ensureHeartbeat() {
  const existing = await chrome.alarms.get(HEARTBEAT_ALARM);
  if (!existing) chrome.alarms.create(HEARTBEAT_ALARM, { periodInMinutes: HEARTBEAT_MINUTES });
}

chrome.runtime.onStartup.addListener(() => heartbeat());
chrome.runtime.onInstalled.addListener(() => heartbeat()); // also fires when the extension is reloaded
ensureHeartbeat();

// Housekeeping: drop the URL entry when a tab closes
chrome.tabs.onRemoved.addListener((tabId) => {
  delete tabUrls[tabId];
});
