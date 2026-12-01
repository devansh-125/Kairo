// Runs the REAL browser_extension/background.js in Node with a pretend `chrome` (no Chrome needed).
// Used by tests/unit/test_background_script.py:  node background_harness.js <scenario>  prints JSON.
// The pretend Chrome: window 1 (minimized) with my Gmail, my WhatsApp (showing) and Kairo's YouTube tab
// (in the purple "Kairo" group), and window 2 with a Google Docs tab. Its debugger (D-41) records every
// command; Kairo's tab holds a pretend page whose full screen needs "a person just acted".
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

// Kairo's YouTube tab, as page.js answers in it. Full screen needs a person, like in real Chrome.
const page = {
  personActed: false,
  media(action) {
    if (action === "fullscreen" && !this.personActed) {
      return { needs_person: true, why: "Chrome lets only a person turn on full screen." };
    }
    return { playing: true, fullscreen: action === "fullscreen" };
  },
  aim() { return this.covered ? { error: "Something covers that element on the page." } : { x: 170, y: 110 }; },
};
const switches = { actAsPerson: true };  // my switches on the extension's page ("Act as a person", D-44)
const accessLevels = [];  // what the extension did to who may read its storage
const debuggerLog = [];

const listener = { addListener() {}, removeListener() {} };
globalThis.chrome = {
  runtime: {
    onStartup: listener, onInstalled: listener, lastError: null, openOptionsPage() {},
    connectNative() { throw new Error("no Kairo bridge in a test"); },
    getManifest: () => ({ version: "test" }),
    reload() { debuggerLog.push(["runtime.reload"]); },
  },
  action: { onClicked: listener },
  alarms: { create() {}, onAlarm: listener },
  storage: {
    onChanged: listener,
    local: {
      get: async (keys) => Object.fromEntries([keys].flat().filter((key) => key in switches)
        .map((key) => [key, switches[key]])),
      setAccessLevel: async (level) => { accessLevels.push(level); },
    },
    session: { set: async () => {} },
  },
  tabGroups: {
    TAB_GROUP_ID_NONE: -1,
    get: async (id) => ({ id, title: id === KAIRO_GROUP ? "Kairo" : "Other" }),
  },
  permissions: { contains: async () => true },  // websites are allowed; the debugger is a normal permission now
  scripting: {
    executeScript: async ({ files, args }) => (files ? [{}] : [{ result: page[args[0]](...args[1]) }]),
  },
  debugger: {
    attach: async (target, version) => { debuggerLog.push(["attach", target.tabId, version]); },
    sendCommand: async (target, method, params) => {
      debuggerLog.push([method, params]);
      if (method === "Runtime.evaluate" && params.userGesture) page.personActed = true;
      return {};
    },
    detach: async (target) => { debuggerLog.push(["detach", target.tabId]); },
  },
  tabs: {
    onUpdated: listener,
    query: async (query) => tabs
      .filter((tab) => query.active === undefined || tab.active === query.active)
      .filter((tab) => query.windowId === undefined || tab.windowId === query.windowId)
      .filter((tab) => !query.lastFocusedWindow || tab.windowId === lastFocused)
      .map((tab) => ({ ...tab })),
    get: async (id) => ({ ...tabs.find((tab) => tab.id === id), status: "complete" }),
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

Object.assign(SCENARIOS, {
  async "fullscreen-as-a-person"() {
    const state = await COMMANDS.media({ tab: 13, action: "fullscreen" });
    return { state, debugger: debuggerLog };
  },

  async "play-needs-no-person"() {
    const state = await COMMANDS.media({ tab: 13, action: "play" });
    return { state, debugger: debuggerLog };
  },

  async "fullscreen-before-i-allowed-it"() {
    switches.actAsPerson = false;
    return { ...(await attempt(() => COMMANDS.media({ tab: 13, action: "fullscreen" }))), debugger: debuggerLog };
  },

  async "click-as-a-person"() {
    const done = await COMMANDS.click({ tab: 13, ref: "e5", expect: {}, as_person: true });
    return { tab: done.tab, debugger: debuggerLog };
  },

  async "reload-answers-first-then-reloads"() {
    const answer = await COMMANDS.reload();
    const before = debuggerLog.length;
    await new Promise((resolve) => setTimeout(resolve, 300));
    return { answer, reloaded_before_answering: before > 0, reloaded_after: debuggerLog.length === 1 };
  },

  async "a-switch-that-is-not-exactly-on"() {
    const answers = [];
    for (const value of [undefined, "true", 1, "yes"]) {
      if (value === undefined) delete switches.actAsPerson; else switches.actAsPerson = value;
      answers.push(await attempt(() => COMMANDS.click({ tab: 13, ref: "e5", expect: {}, as_person: true })));
    }
    return { answers, debugger: debuggerLog };
  },

  async "storage-is-locked"() {
    return { accessLevels };
  },

  async "a-covered-click-still-lets-go-of-the-debugger"() {
    page.covered = true;
    return { ...(await attempt(() => COMMANDS.click({ tab: 13, ref: "e5", expect: {}, as_person: true }))),
             debugger: debuggerLog };
  },
});

SCENARIOS[process.argv[2]]().then((result) => {
  process.stdout.write(JSON.stringify(result));
});
