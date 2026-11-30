// Runs the REAL browser_extension/background.js in Node with a pretend `chrome` (no Chrome needed).
// Used by tests/unit/test_background_script.py:  node background_harness.js <scenario>  prints JSON.
// The pretend Chrome: window 1 (minimized) with my Gmail, my WhatsApp (showing) and Kairo's YouTube tab
// (in the purple "Kairo" group), and window 2 with a Google Docs tab.
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const BACKGROUND_JS = path.join(__dirname, "..", "..", "browser_extension", "background.js");
const KAIRO_GROUP = 7;

const tabs = [
  { id: 11, windowId: 1, index: 0, active: false, groupId: -1, title: "Inbox (3) - Gmail", url: "https://mail.google.com/mail/u/0/" },
  { id: 12, windowId: 1, index: 1, active: true, groupId: -1, title: "(5) WhatsApp", url: "https://web.whatsapp.com/" },
  { id: 13, windowId: 1, index: 2, active: false, groupId: KAIRO_GROUP, title: "ishq - YouTube", url: "https://www.youtube.com/results?search_query=ishq" },
  { id: 21, windowId: 2, index: 0, active: true, groupId: -1, title: "Kairo plan - Google Docs", url: "https://docs.google.com/document/d/1" },
];
const windows = { 1: { id: 1, state: "minimized" }, 2: { id: 2, state: "normal" } };
let lastFocused = 1;
const windowChanges = [];

const listener = { addListener() {} };
globalThis.chrome = {
  runtime: {
    onStartup: listener, onInstalled: listener, lastError: null, openOptionsPage() {},
    connectNative() { throw new Error("no Kairo bridge in a test"); },
    getManifest: () => ({ version: "test" }),
  },
  action: { onClicked: listener },
  alarms: { create() {}, onAlarm: listener },
  storage: { onChanged: listener, local: { get: async () => ({}) }, session: { set: async () => {} } },
  tabGroups: {
    TAB_GROUP_ID_NONE: -1,
    get: async (id) => ({ id, title: id === KAIRO_GROUP ? "Kairo" : "Other" }),
  },
  tabs: {
    query: async (query) => tabs
      .filter((tab) => query.active === undefined || tab.active === query.active)
      .filter((tab) => query.windowId === undefined || tab.windowId === query.windowId)
      .filter((tab) => !query.lastFocusedWindow || tab.windowId === lastFocused)
      .map((tab) => ({ ...tab })),
    get: async (id) => ({ ...tabs.find((tab) => tab.id === id) }),
    update: async (id, change) => {
      const chosen = tabs.find((tab) => tab.id === id);
      if (change.active) for (const tab of tabs) if (tab.windowId === chosen.windowId) tab.active = tab.id === id;
      return { ...chosen };
    },
  },
  windows: {
    get: async (id) => ({ ...windows[id] }),
    update: async (id, change) => {
      windowChanges.push({ window: id, ...change });
      if (change.state) windows[id].state = change.state;
      if (change.focused) lastFocused = id;
      return { ...windows[id] };
    },
  },
};

vm.runInThisContext(fs.readFileSync(BACKGROUND_JS, "utf8"));
const COMMANDS = vm.runInThisContext("COMMANDS");
const showing = () => tabs.filter((tab) => tab.active && tab.windowId === lastFocused).map((tab) => tab.id)[0];

async function attempt(job) {
  try {
    return await job();
  } catch (error) {
    return { error: error.message };
  }
}

const SCENARIOS = {
  async "switch-like-a-person"() {
    const steps = {};
    for (const to of ["next", "previous", "1", "last", "whatsapp web", "docs"]) {
      steps[to] = { ...(await COMMANDS.switch_tab({ to })), showing: showing() };
    }
    return steps;
  },

  async "the-first-switch-brings-the-minimized-window-back"() {
    await COMMANDS.switch_tab({ to: "next" });
    return windowChanges;
  },

  async "a-dry-run-switches-nothing"() {
    const answer = await COMMANDS.switch_tab({ to: "gmail", dry_run: true });
    return { answer, showing: showing(), window_changes: windowChanges.length };
  },

  async "tabs-that-are-not-there"() {
    return {
      number: await attempt(() => COMMANDS.switch_tab({ to: "7" })),
      words: await attempt(() => COMMANDS.switch_tab({ to: "netflix" })),
      empty: await attempt(() => COMMANDS.switch_tab({ to: "  " })),
    };
  },
};

SCENARIOS[process.argv[2]]().then((result) => {
  process.stdout.write(JSON.stringify(result));
});
