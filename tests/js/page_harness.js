// Runs the REAL browser_extension/page.js in Node, on a tiny pretend page (no Chrome needed).
// Used by tests/unit/test_page_script.py:  node page_harness.js <scenario>  prints the result as JSON.
// Why: the Python FakeChrome compares dicts, where key order never matters; page.js compares in
// JavaScript, after Chrome's Native Messaging sorted the keys. Only running page.js itself shows that.
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const PAGE_JS = path.join(__dirname, "..", "..", "browser_extension", "page.js");

// A text box: every value Kairo sets is kept, so a test sees the typing letter by letter.
class FakeInput {
  set value(text) { (this.typed ||= []).push(text); }
  get value() { return this.typed ? this.typed[this.typed.length - 1] : ""; }
}
globalThis.HTMLInputElement = FakeInput;
globalThis.HTMLTextAreaElement = FakeInput;

function fakeElement({ tagName, innerText = "", href, attributes = {} }) {
  const attrs = { ...attributes };
  const el = tagName === "INPUT" ? Object.create(FakeInput.prototype) : { value: "" };
  return Object.assign(el, {
    tagName, innerText, href, labels: null, form: null, isContentEditable: false, clicked: false,
    getAttribute: (name) => (name in attrs ? attrs[name] : null),
    setAttribute: (name, value) => { attrs[name] = String(value); },
    getBoundingClientRect: () => ({ left: 10, top: 20, width: 320, height: 180 }),
    querySelector: () => null,
    closest: () => null,
    scrollIntoView() {},
    focus() {},
    dispatchEvent: () => true,
    click() { this.clicked = true; },
  });
}

const markers = [];  // the purple boxes Kairo put on the page

function fakeMedia({ duration = 245, blocked = false } = {}) {
  return {
    tagName: "VIDEO", paused: true, ended: false, muted: false, currentTime: 0, duration,
    getBoundingClientRect: () => ({ width: 1280, height: 720 }),
    play() {
      if (blocked) return Promise.reject(Object.assign(new Error("play() failed"), { name: "NotAllowedError" }));
      this.paused = false;
      return Promise.resolve();
    },
    pause() { this.paused = true; },
  };
}

function setUpPage(elements, media = []) {
  globalThis.location = { href: "https://www.youtube.com/results?search_query=ishq" };
  globalThis.getComputedStyle = () => ({ visibility: "visible", display: "block" });
  globalThis.CSS = { escape: (value) => value };
  globalThis.document = {
    title: "ishq - YouTube",
    body: { innerText: "Ishq\nFaheem Abdullah", appendChild: (marker) => markers.push(marker) },
    querySelector: () => null,
    createElement: () => ({ style: {}, setAttribute() {}, remove() { this.removed = true; } }),
    querySelectorAll(selector) {
      const byRef = /^\[([\w-]+)="(.+)"\]$/.exec(selector);
      if (byRef) return elements.filter((el) => el.getAttribute(byRef[1]) === byRef[2]);
      if (selector === "video, audio") return media;
      if (selector === "input") return [];
      return elements;
    },
  };
  vm.runInThisContext(fs.readFileSync(PAGE_JS, "utf8"));
}

// What Chrome's Native Messaging does to every message: the keys come out sorted.
function sortedKeys(value) {
  if (Array.isArray(value)) return value.map(sortedKeys);
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.keys(value).sort().map((key) => [key, sortedKeys(value[key])]));
  }
  return value;
}

const SONG = "Ishq Official Lyrical Video I Amir Ameer | Faheem Abdullah";
const SCENARIOS = {
  async "click-after-chrome-sorts-keys"() {
    const link = fakeElement({ tagName: "A", innerText: SONG, href: "https://www.youtube.com/watch?v=hHuG7FIKgtc",
                               attributes: { href: "/watch?v=hHuG7FIKgtc" } });
    setUpPage([link]);
    const ref = globalThis.__kairo.snapshot(1000).elements[0].ref;
    const described = globalThis.__kairo.describe(ref).element;
    const fromChrome = sortedKeys(described);
    return {
      order_differs: JSON.stringify(fromChrome) !== JSON.stringify(described),
      result: await globalThis.__kairo.click(ref, fromChrome),
      clicked: link.clicked,
      pointed: markers.length === 1,
    };
  },

  async "click-after-the-page-changed"() {
    const button = fakeElement({ tagName: "BUTTON", innerText: "Subscribe" });
    setUpPage([button]);
    const ref = globalThis.__kairo.snapshot(1000).elements[0].ref;
    const described = sortedKeys(globalThis.__kairo.describe(ref).element);
    button.innerText = "Unsubscribe";
    return { result: await globalThis.__kairo.click(ref, described), clicked: button.clicked };
  },

  // The user watches for almost a second; the button changes in that time. Kairo checks again and stops.
  async "the-page-changes-while-you-watch"() {
    const button = fakeElement({ tagName: "BUTTON", innerText: "Next video" });
    setUpPage([button]);
    const ref = globalThis.__kairo.snapshot(1000).elements[0].ref;
    const described = sortedKeys(globalThis.__kairo.describe(ref).element);
    setTimeout(() => { button.innerText = "Delete video"; }, 500);
    const result = await globalThis.__kairo.click(ref, described);
    return { result, clicked: button.clicked, box_gone: markers.every((marker) => marker.style.opacity === "0") };
  },

  async "type-letter-by-letter"() {
    const box = fakeElement({ tagName: "INPUT", attributes: { name: "search_query", placeholder: "Search" } });
    setUpPage([box]);
    const ref = globalThis.__kairo.snapshot(1000).elements[0].ref;
    const described = sortedKeys(globalThis.__kairo.describe(ref).element);
    const started = Date.now();
    const result = await globalThis.__kairo.type(ref, "ishq", false, described);
    return { result, typed: box.typed, pointed: markers.length === 1, ms: Date.now() - started };
  },

  async "type-a-long-text"() {
    const box = fakeElement({ tagName: "INPUT", attributes: { name: "q" } });
    setUpPage([box]);
    const ref = globalThis.__kairo.snapshot(1000).elements[0].ref;
    const text = "a long message ".repeat(40);
    const started = Date.now();
    await globalThis.__kairo.type(ref, text, false, sortedKeys(globalThis.__kairo.describe(ref).element));
    return { steps: box.typed.length, last_is_all: box.typed[box.typed.length - 1] === text, ms: Date.now() - started };
  },

  "a-long-name-with-an-emoji"() {
    setUpPage([fakeElement({ tagName: "A", innerText: "a".repeat(99) + "🍀 Lofi", href: "https://www.youtube.com/watch?v=x" })]);
    const name = globalThis.__kairo.snapshot(1000).elements[0].name;
    const lone = /[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/;
    return { name, characters: Array.from(name).length, half_an_emoji: lone.test(name) };
  },

  async media() {
    setUpPage([], [fakeMedia()]);
    const steps = {};
    for (const [action, seconds] of [["play", 10], ["forward", 30], ["back", 10], ["pause", 10], ["mute", 10],
                                     ["unmute", 10], ["forward", 9999], ["restart", 10]]) {
      steps[`${action} ${seconds}`] = await globalThis.__kairo.media(action, seconds);
    }
    return steps;
  },

  async "media-blocked-by-chrome"() {
    setUpPage([], [fakeMedia({ blocked: true })]);
    return globalThis.__kairo.media("play", 10);
  },

  async "media-on-a-page-without-video"() {
    setUpPage([]);
    return globalThis.__kairo.media("pause", 10);
  },

  "an-old-copy-is-replaced"() {
    globalThis.__kairo = { version: 2, snapshot: () => "old" };
    setUpPage([]);
    return { version: globalThis.__kairo.version, has_media: typeof globalThis.__kairo.media === "function" };
  },
};

Promise.resolve(SCENARIOS[process.argv[2]]()).then((result) => {
  process.stdout.write(JSON.stringify(result));
});
