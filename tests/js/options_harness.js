// Runs the REAL browser_extension/options.js in Node with a pretend page and a pretend `chrome`.
// Used by tests/unit/test_options_script.py:  node options_harness.js <scenario>  prints JSON.
// The pretend Chrome remembers what was stored, which permissions were asked for, and what Chrome answered.
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const OPTIONS_JS = path.join(__dirname, "..", "..", "browser_extension", "options.js");
const IDS = ["name", "save", "saved", "websites", "person", "status", "statusText", "version", "reload", "note"];

function element(id) {
  const listeners = {};
  const classes = new Set();
  return {
    id, value: "", checked: false, textContent: "", hidden: true, dataset: {}, offsetWidth: 0,
    classList: { add: (name) => classes.add(name), remove: (name) => classes.delete(name), has: (name) => classes.has(name) },
    addEventListener: (type, handler) => { (listeners[type] = listeners[type] || []).push(handler); },
    fire: (type) => Promise.all((listeners[type] || []).map((handler) => handler())),
  };
}

const page = Object.fromEntries(IDS.map((id) => [id, element(id)]));
globalThis.document = { getElementById: (id) => page[id], activeElement: null };

const stored = {};
const session = {};
const permissionCalls = [];
let websitesAllowed = false;
let chromeSaysYes = true;
let reloaded = false;
globalThis.chrome = {
  storage: {
    local: {
      get: async (keys) => Object.fromEntries([keys].flat().filter((key) => key in stored).map((key) => [key, stored[key]])),
      set: async (values) => { Object.assign(stored, values); },
    },
    session: { get: async () => ({ ...session }) },
    onChanged: { addListener() {} },
  },
  permissions: {
    contains: async () => websitesAllowed,
    request: async (asked) => { permissionCalls.push(["request", asked]); websitesAllowed = chromeSaysYes; return chromeSaysYes; },
    remove: async (asked) => { permissionCalls.push(["remove", asked]); websitesAllowed = false; return true; },
  },
  runtime: { getManifest: () => ({ version: "0.6.0" }), reload: () => { reloaded = true; } },
};

const settle = () => new Promise((resolve) => setTimeout(resolve, 20));

async function load() {
  vm.runInThisContext(fs.readFileSync(OPTIONS_JS, "utf-8"), { filename: OPTIONS_JS });
  await settle();
}

function view() {
  return {
    stored, permissionCalls, reloaded,
    websites: page.websites.checked, person: page.person.checked, name: page.name.value,
    status: page.statusText.textContent, state: page.status.dataset.state, version: page.version.textContent,
    note: page.note.hidden ? "" : page.note.textContent, saved_shown: page.saved.classList.has("show"),
  };
}

const SCENARIOS = {
  async "opens-with-everything-off"() {
    await load();
    return view();
  },

  async "person-on-then-off"() {
    await load();
    page.person.checked = true;  // my click
    await page.person.fire("change");
    const on = view().stored.actAsPerson;
    page.person.checked = false;
    await page.person.fire("change");
    return { on, off: view().stored.actAsPerson, person: page.person.checked };
  },

  async "websites-refused-by-chrome"() {
    chromeSaysYes = false;
    await load();
    page.websites.checked = true;
    await page.websites.fire("change");
    await settle();
    return view();
  },

  async "websites-on-then-off"() {
    await load();
    page.websites.checked = true;
    await page.websites.fire("change");
    await settle();
    const on = page.websites.checked;
    page.websites.checked = false;
    await page.websites.fire("change");
    await settle();
    return { on, ...view() };
  },

  async "save-a-name"() {
    await load();
    page.name.value = "  College  ";
    await page.save.fire("click");
    return view();
  },

  async "connected"() {
    session.status = "Connected to Kairo as “Personal”";
    stored.name = "Personal";
    stored.actAsPerson = true;
    await load();
    await page.reload.fire("click");
    return view();
  },
};

SCENARIOS[process.argv[2]]().then((result) => process.stdout.write(JSON.stringify(result)));
