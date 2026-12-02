// Kairo's Chrome extension (D-36). It connects to Kairo's bridge on this laptop through Chrome's
// Native Messaging (no network port: Chrome itself starts the bridge, and only this extension, by its
// fixed ID, may talk to it). It reads, clicks and types ONLY in tabs of the purple "Kairo" tab group:
// your other tabs (Gmail, WhatsApp...) are never read or acted in, unless you drag one into the group.
// It may SWITCH to any tab, like you pressing Ctrl+Tab (D-40): that shows a tab, it never reads it.
// Kairo's rules (which sites, which clicks need your card, never passwords) live in Kairo's own code.
// Nothing else can use this extension: it declares no externally_connectable, so web pages and other
// extensions cannot send it messages, and it listens only to Kairo's bridge.

const HOST = "com.kairo.browser";
const GROUP_TITLE = "Kairo";
const LOAD_TIMEOUT_MS = 20000;
const AFTER_ACTION_MS = 800;
const WEBSITES = { origins: ["http://*/*", "https://*/*"] };  // asked for once, on the options page
let port = null;

// The extension's storage holds my switches (like "act as a person", D-44). Only the extension's own pages
// and this service worker may read or change it: never page.js inside a web page, so never a web page.
chrome.storage.local.setAccessLevel?.({ accessLevel: "TRUSTED_CONTEXTS" })?.catch(() => {});

// ---------- The connection to Kairo ----------

async function profileName() {
  const { name } = await chrome.storage.local.get("name");
  return name || "Chrome profile";
}

function connect() {
  if (port) return;
  try {
    port = chrome.runtime.connectNative(HOST);
  } catch (error) {
    port = null;
    return;
  }
  port.onMessage.addListener(onMessage);
  port.onDisconnect.addListener(() => {
    const why = chrome.runtime.lastError ? chrome.runtime.lastError.message : "closed";
    port = null;
    chrome.storage.session.set({ status: "Not connected: " + why });
  });
  profileName().then((name) => {
    if (!port) return;
    port.postMessage({ type: "hello", profile: name, version: chrome.runtime.getManifest().version });
    chrome.storage.session.set({ status: "Connected to Kairo as “" + name + "”" });
  });
}

chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener((details) => {
  connect();
  if (details.reason === "install") chrome.runtime.openOptionsPage();  // name this profile, allow websites
});
chrome.action.onClicked.addListener(() => chrome.runtime.openOptionsPage());
chrome.alarms.create("kairo-reconnect", { periodInMinutes: 1 });  // try again if Kairo was not set up yet
chrome.alarms.onAlarm.addListener((alarm) => { if (alarm.name === "kairo-reconnect") connect(); });
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.name && port) {  // a new profile name: say hello again under it
    port.disconnect();
    port = null;
    connect();
  }
});
connect();

async function onMessage(message) {
  if (!message || message.type !== "command") return;
  let reply;
  try {
    const command = COMMANDS[message.cmd];
    if (!command) throw new Error("Unknown command: " + message.cmd);
    reply = { type: "reply", id: message.id, ok: true, result: await command(message.args || {}) };
  } catch (error) {
    reply = { type: "reply", id: message.id, ok: false, error: String(error && error.message || error) };
  }
  if (port) port.postMessage(reply);
}

// ---------- Kairo's tabs: the purple "Kairo" group ----------

async function isKairoTab(tabId) {
  const tab = await chrome.tabs.get(tabId);
  if (tab.groupId === chrome.tabGroups.TAB_GROUP_ID_NONE) return false;
  const group = await chrome.tabGroups.get(tab.groupId);
  return group.title === GROUP_TITLE;
}

async function requireKairoTab(tabId) {
  if (typeof tabId !== "number") throw new Error("Give the tab number from browser_open or browser_tabs.");
  if (!(await chrome.permissions.contains(WEBSITES))) {
    throw new Error("Kairo may not work on websites in this profile yet. The user should open the Kairo " +
                    "extension's options (click its icon) and press “Allow on websites”.");
  }
  let ours = false;
  try {
    ours = await isKairoTab(tabId);
  } catch (error) {
    throw new Error("That tab is closed. Open the page again.");
  }
  if (!ours) throw new Error("Kairo only works in tabs of its purple “Kairo” group, and this tab is not in it.");
}

async function addToGroup(tab) {
  const groups = await chrome.tabGroups.query({ title: GROUP_TITLE, windowId: tab.windowId });
  if (groups.length) {
    await chrome.tabs.group({ tabIds: tab.id, groupId: groups[0].id });
    return;
  }
  const groupId = await chrome.tabs.group({ tabIds: tab.id, createProperties: { windowId: tab.windowId } });
  await chrome.tabGroups.update(groupId, { title: GROUP_TITLE, color: "purple" });
}

function waitForLoad(tabId) {
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(timer);
      chrome.tabs.onUpdated.removeListener(listener);
      resolve();
    };
    const listener = (id, change) => { if (id === tabId && change.status === "complete") done(); };
    const timer = setTimeout(done, LOAD_TIMEOUT_MS);
    chrome.tabs.onUpdated.addListener(listener);
    chrome.tabs.get(tabId).then((tab) => { if (tab.status === "complete") done(); }, done);
  });
}

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// You see what Kairo does (D-39): the tab it works in becomes the one showing, and its Chrome window
// comes to the front of the screen (out of the taskbar if it was minimized).
async function show(tabId) {
  const tab = await chrome.tabs.update(tabId, { active: true });
  const window = await chrome.windows.get(tab.windowId);
  if (window.state === "minimized") await chrome.windows.update(window.id, { state: "normal" });
  await chrome.windows.update(window.id, { focused: true });
}

async function pageOf(tabId) {
  const tab = await chrome.tabs.get(tabId);
  return { tab: tabId, url: tab.url || tab.pendingUrl || "", title: tab.title || "" };
}

async function onPage(tabId, name, ...args) {
  await chrome.scripting.executeScript({ target: { tabId }, files: ["page.js"] });
  const [injection] = await chrome.scripting.executeScript({
    target: { tabId },
    func: (job, values) => globalThis.__kairo[job](...values),
    args: [name, args],
  });
  const result = injection && injection.result;
  if (!result) throw new Error("Kairo could not reach this page (it may be a page Chrome protects).");
  if (result.error) throw new Error(result.error);
  return result;
}

// ---------- Acting as a person, for what Chrome lets only a person do (D-41) ----------
// Full screen, picture-in-picture and starting sound need a REAL click or key press just before. Kairo's
// script clicks are not real (Chrome marks them isTrusted = false), so Chrome refuses them. Chrome's
// debugger (its DevTools protocol, the way test tools drive Chrome) gives input Chrome treats as a person's.
// Chrome never lets the debugger be an optional permission, so it is a normal one, and Kairo uses it only
// while MY switch "Act as a person" is on (D-44): turned on by me on the extension's page, checked every time.
// While Kairo uses it, Chrome shows the bar "Kairo started debugging this browser"; Kairo lets go right after.

const PERSON_SWITCH = "actAsPerson";  // set only by the extension's page (options.js), from my click
const PERSON_OFF = "Kairo can do this itself once the user turns on “Act as a person” on Kairo's page in Chrome " +
                   "(click the Kairo icon in Chrome's toolbar).";

async function personAllowed() {
  const stored = await chrome.storage.local.get(PERSON_SWITCH);
  return stored[PERSON_SWITCH] === true;
}
const DEBUGGER_BAR_MS = 400;  // the debugger's bar pushes the page down: wait before measuring where to click

async function asPerson(tabId, job) {
  if (!(await personAllowed())) throw new Error(PERSON_OFF);
  const target = { tabId };
  await chrome.debugger.attach(target, "1.3");
  try {
    return await job((method, params) => chrome.debugger.sendCommand(target, method, params));
  } finally {
    await chrome.debugger.detach(target).catch(() => {});
  }
}

// One real "a person just acted" moment in the tab, which the page's code then uses at once.
function personMoment(command) {
  return command("Runtime.evaluate", { expression: "0", userGesture: true });
}

// A real left click at a point of the visible page, in CSS pixels from its top left.
async function personClick(command, x, y) {
  const at = { x, y, button: "left", clickCount: 1 };
  await command("Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
  await command("Input.dispatchMouseEvent", { type: "mousePressed", ...at });
  await command("Input.dispatchMouseEvent", { type: "mouseReleased", ...at });
}

// ---------- Switching tabs the way you do (D-40) ----------

async function tabsInOrder(windowId) {
  return (await chrome.tabs.query({ windowId })).sort((first, second) => first.index - second.index);
}

// "next", "previous", "first", "last", a position ("3"), or words from a tab's name or address. The words
// are matched here, so Kairo's AI never sees the names of your other tabs.
async function tabToShow(to) {
  const wanted = String(to || "").trim().toLowerCase();
  const [current] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  const row = current ? await tabsInOrder(current.windowId) : [];
  if (["next", "previous", "first", "last"].includes(wanted) || /^\d+$/.test(wanted)) {
    if (!row.length) throw new Error("No Chrome window is open in this profile.");
    const here = row.findIndex((tab) => tab.id === current.id);
    if (wanted === "next") return row[(here + 1) % row.length];
    if (wanted === "previous") return row[(here + row.length - 1) % row.length];
    if (wanted === "first") return row[0];
    if (wanted === "last") return row[row.length - 1];
    const tab = row[Number(wanted) - 1];
    if (!tab) throw new Error(`This Chrome window has ${row.length} tabs, so there is no tab ${wanted}.`);
    return tab;
  }
  const words = wanted.split(/\s+/).filter(Boolean);
  if (!words.length) throw new Error("Say which tab: next, previous, first, last, a number, or words from its name.");
  const fits = (tab) => words.every((word) => `${tab.title || ""} ${tab.url || ""}`.toLowerCase().includes(word));
  const found = row.find(fits) || (await chrome.tabs.query({})).find(fits);
  if (!found) throw new Error(`No open tab has “${to}” in its name or address.`);
  return found;
}

function siteOf(url) {
  try {
    return new URL(url).hostname;
  } catch (error) {
    return "";
  }
}

// ---------- What Kairo can ask for ----------

const COMMANDS = {
  async open({ url }) {
    let tab;
    try {
      tab = await chrome.tabs.create({ url, active: true });
    } catch (error) {  // no Chrome window open in this profile
      const window = await chrome.windows.create({ url, focused: true });
      tab = window.tabs[0];
    }
    await addToGroup(tab);
    await chrome.windows.update(tab.windowId, { focused: true });
    await waitForLoad(tab.id);
    return pageOf(tab.id);
  },

  async page({ tab }) {
    await requireKairoTab(tab);
    return pageOf(tab);
  },

  async read({ tab, max_text }) {
    await requireKairoTab(tab);
    await show(tab);
    return onPage(tab, "snapshot", max_text || 6000);
  },

  async describe({ tab, ref }) {
    await requireKairoTab(tab);
    return onPage(tab, "describe", ref);
  },

  async click({ tab, ref, expect, as_person }) {
    await requireKairoTab(tab);
    await show(tab);
    if (as_person) {
      await asPerson(tab, async (command) => {
        await pause(DEBUGGER_BAR_MS);
        const { x, y } = await onPage(tab, "aim", ref, expect);
        await personClick(command, x, y);
      });
    } else {
      await onPage(tab, "click", ref, expect);
    }
    await pause(AFTER_ACTION_MS);
    await waitForLoad(tab);
    return pageOf(tab);
  },

  async type({ tab, ref, text, enter, expect }) {
    await requireKairoTab(tab);
    await show(tab);
    await onPage(tab, "type", ref, text, !!enter, expect);
    if (enter) {
      await pause(AFTER_ACTION_MS);
      await waitForLoad(tab);
    }
    return pageOf(tab);
  },

  async show({ tab }) {
    await requireKairoTab(tab);
    await show(tab);
    return pageOf(tab);
  },

  // The title goes back to Kairo's own code only, to find this Chrome window on the screen; Kairo's
  // browser server never passes it on to the AI.
  async switch_tab({ to, dry_run }) {
    const tab = await tabToShow(to);
    const row = await tabsInOrder(tab.windowId);
    if (!dry_run) await show(tab.id);
    return {
      tab: tab.id, site: siteOf(tab.url || tab.pendingUrl || ""), title: tab.title || "",
      position: row.findIndex((other) => other.id === tab.id) + 1, of: row.length, kairo_tab: await isKairoTab(tab.id),
    };
  },

  // First as Kairo; only if Chrome wants a person, once more with one real moment from the debugger.
  async media({ tab, action, seconds, speed }) {
    await requireKairoTab(tab);
    await show(tab);
    const run = () => onPage(tab, "media", action, seconds || 10, speed || 1);
    let state = await run();
    if (state.needs_person) {
      const why = state.why;
      if (!(await personAllowed())) throw new Error(`${why} ${PERSON_OFF}`);
      state = await asPerson(tab, async (command) => {
        await personMoment(command);
        return run();
      });
      if (state.needs_person) throw new Error(`${why} Chrome refused even so; the user can press F or play.`);
    }
    return { ...state, title: (await chrome.tabs.get(tab)).title || "" };  // to find its window on the screen
  },

  async scroll({ tab, direction, ref }) {
    await requireKairoTab(tab);
    await show(tab);
    const where = await onPage(tab, "scroll", direction, ref || "");
    return { ...where, title: (await chrome.tabs.get(tab)).title || "" };
  },

  async tabs() {
    const all = await chrome.tabs.query({});
    const ours = [];
    for (const tab of all) {
      if (await isKairoTab(tab.id)) {
        ours.push({ tab: tab.id, url: tab.url || "", title: tab.title || "", active: tab.active });
      }
    }
    return { tabs: ours };
  },

  // Kairo on this PC is newer than this extension (D-42): answer first, then load the newest files from this
  // PC. Chrome then starts a new bridge, and its hello tells Kairo the new version.
  async reload() {
    setTimeout(() => chrome.runtime.reload(), 200);
    return { reloading: true };
  },

  async close({ tab }) {
    await requireKairoTab(tab);
    await chrome.tabs.remove(tab);
    return { closed: tab };
  },
};
