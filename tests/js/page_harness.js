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
    contains(other) { return other === this; },
    click() { this.clicked = true; },
  });
}

const markers = [];  // the purple boxes Kairo put on the page

function fakeMedia({ duration = 245, blocked = false, player = null } = {}) {
  return {
    tagName: "VIDEO", paused: true, ended: false, muted: false, currentTime: 0, duration, playbackRate: 1,
    parentElement: player,
    getBoundingClientRect: () => ({ width: 1280, height: 720 }),
    play() {
      if (blocked) return Promise.reject(Object.assign(new Error("play() failed"), { name: "NotAllowedError" }));
      this.paused = false;
      return Promise.resolve();
    },
    pause() { this.paused = true; },
    async requestFullscreen() { document.fullscreenElement = this; },
    async requestPictureInPicture() { document.pictureInPictureElement = this; },
  };
}

// YouTube's player around the video: its own "Full screen (f)" button puts the whole player in full screen.
function fakePlayer() {
  const player = { parentElement: null };
  const button = fakeElement({ tagName: "BUTTON", attributes: { "aria-label": "Full screen (f)" } });
  button.click = () => { button.clicked = true; document.fullscreenElement = player; };
  player.querySelectorAll = () => [button];
  return { player, button };
}

// Chrome's "a person just clicked or pressed a key" (user activation). The debugger gives one (D-41).
function personJustActed(isActive) {
  Object.defineProperty(globalThis.navigator, "userActivation", { value: { isActive }, configurable: true });
}

let coveredBy = null;  // something on top of the element (a pop-up), for elementFromPoint
const scrolling = { scrollTop: 0, scrollHeight: 3000 };

function setUpPage(elements, media = []) {
  globalThis.location = { href: "https://www.youtube.com/results?search_query=ishq" };
  globalThis.getComputedStyle = () => ({ visibility: "visible", display: "block" });
  globalThis.CSS = { escape: (value) => value };
  globalThis.window = globalThis;
  globalThis.innerHeight = 1000;
  globalThis.scrollTo = ({ top }) => { scrolling.scrollTop = Math.max(0, Math.min(top, scrolling.scrollHeight - 1000)); };
  personJustActed(false);
  globalThis.document = {
    title: "ishq - YouTube",
    body: { innerText: "Ishq\nFaheem Abdullah", appendChild: (marker) => markers.push(marker) },
    querySelector: () => null,
    createElement: () => ({ style: {}, setAttribute() {}, remove() { this.removed = true; } }),
    elementFromPoint: () => coveredBy || elements[0],
    scrollingElement: scrolling,
    fullscreenElement: null,
    pictureInPictureElement: null,
    async exitFullscreen() { this.fullscreenElement = null; },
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

  async "fullscreen-without-a-person"() {
    setUpPage([], [fakeMedia({ player: fakePlayer().player })]);
    return globalThis.__kairo.media("fullscreen", 10, 1);
  },

  async "fullscreen-as-a-person-uses-the-players-button"() {
    const { player, button } = fakePlayer();
    setUpPage([], [fakeMedia({ player })]);
    personJustActed(true);
    const state = await globalThis.__kairo.media("fullscreen", 10, 1);
    return { state, button_clicked: button.clicked === true, whole_player: document.fullscreenElement === player };
  },

  async "fullscreen-that-arrives-late"() {
    const { player, button } = fakePlayer();
    button.click = () => { setTimeout(() => { document.fullscreenElement = player; }, 2500); };  // a slow player
    setUpPage([], [fakeMedia({ player })]);
    personJustActed(true);
    return globalThis.__kairo.media("fullscreen", 10, 1);
  },

  async "fullscreen-as-a-person-without-a-button"() {
    const video = fakeMedia({ player: { parentElement: null, querySelectorAll: () => [] } });
    setUpPage([], [video]);
    personJustActed(true);
    const state = await globalThis.__kairo.media("fullscreen", 10, 1);
    const left = await globalThis.__kairo.media("exit_fullscreen", 10, 1);
    return { state, the_video: document.fullscreenElement === null && state.fullscreen, left };
  },

  async "picture-in-picture-and-speed"() {
    setUpPage([], [fakeMedia()]);
    const before = await globalThis.__kairo.media("picture_in_picture", 10, 1);
    personJustActed(true);
    const after = await globalThis.__kairo.media("picture_in_picture", 10, 1);
    const faster = await globalThis.__kairo.media("speed", 10, 1.5);
    return { before, after: after.picture_in_picture, speed: faster.speed };
  },

  async "aim-a-real-click"() {
    const button = fakeElement({ tagName: "BUTTON", innerText: "Play" });
    setUpPage([button]);
    const ref = globalThis.__kairo.snapshot(1000).elements[0].ref;
    const expected = sortedKeys(globalThis.__kairo.describe(ref).element);
    const free = await globalThis.__kairo.aim(ref, expected);
    coveredBy = fakeElement({ tagName: "DIV", innerText: "Accept cookies" });
    const covered = await globalThis.__kairo.aim(ref, expected);
    return { free, covered, clicked: button.clicked };
  },

  async "scroll-like-the-mouse-wheel"() {
    setUpPage([]);
    const steps = {};
    for (const direction of ["down", "down", "bottom", "up", "top"]) {
      steps[`${Object.keys(steps).length} ${direction}`] = { ...(await globalThis.__kairo.scroll(direction)),
                                                             at: scrolling.scrollTop };
    }
    return steps;
  },

  "an-old-copy-is-replaced"() {
    globalThis.__kairo = { version: 4, snapshot: () => "old" };
    setUpPage([]);
    return { version: globalThis.__kairo.version, has_media: typeof globalThis.__kairo.media === "function" };
  },
};

Promise.resolve(SCENARIOS[process.argv[2]]()).then((result) => {
  process.stdout.write(JSON.stringify(result));
});
