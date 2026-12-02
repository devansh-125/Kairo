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

// Chrome's mouse events, as plain records (Node has none): a fake element keeps the types it received.
globalThis.MouseEvent = class MouseEvent {
  constructor(type, init = {}) { Object.assign(this, init); this.type = type; }
};
globalThis.PointerEvent = class PointerEvent extends globalThis.MouseEvent {};

// ---------- A tiny app page with a real tree (D-48): WhatsApp Web's chat list and messages ----------

// One simple CSS selector: "*", "button", "a[href]", "[role='row']", "[aria-hidden='true']", "[data-kairo-x=\"e1\"]".
function matchesOne(el, part) {
  part = part.trim();
  if (part === "*") return true;
  const found = /^([a-z]*)((?:\[[^\]]+\])*)$/i.exec(part);
  if (!found) return false;
  if (found[1] && el.tagName.toLowerCase() !== found[1].toLowerCase()) return false;
  for (const [, name, , value] of found[2].matchAll(/\[([\w-]+)(=['"]?([^'"\]]*)['"]?)?\]/g)) {
    const actual = el.getAttribute(name);
    if (actual === null || (value !== undefined && actual !== value)) return false;
  }
  return true;
}

function below(el) {
  return el.children.flatMap((child) => [child, ...below(child)]);
}

function node(tagName, { role, label, text = "", children = [], box, scroll, attributes = {} } = {}) {
  const attrs = { ...attributes, ...(role ? { role } : {}), ...(label ? { "aria-label": label } : {}) };
  const el = {
    tagName, children, parentElement: null, events: [], clicked: false, labels: null, form: null,
    isContentEditable: false, value: "",
    get innerText() { return text || children.map((child) => child.innerText).filter(Boolean).join("\n"); },
    getAttribute: (name) => (name in attrs ? attrs[name] : null),
    setAttribute: (name, value) => { attrs[name] = String(value); },
    getBoundingClientRect: () => box || { left: 0, top: 0, width: 300, height: 60 },
    matches: (selectors) => selectors.split(",").some((part) => matchesOne(el, part)),
    closest(selectors) {
      for (let at = el; at; at = at.parentElement) if (at.matches(selectors)) return at;
      return null;
    },
    querySelectorAll: (selectors) => below(el).filter((inner) => inner.matches(selectors)),
    querySelector: (selectors) => el.querySelectorAll(selectors)[0] || null,
    contains(other) {
      for (let at = other; at; at = at.parentElement) if (at === el) return true;
      return false;
    },
    dispatchEvent(event) { el.events.push(event.type); return true; },
    click() { el.clicked = true; el.events.push("click"); },
    scrollIntoView() {},
    focus() {},
    scrollHeight: scroll ? scroll.height : 0, clientHeight: scroll ? scroll.client : 0, scrollTop: scroll ? scroll.top : 0,
    overflowY: scroll ? "auto" : "visible",
    scrollTo({ top, behavior }) {
      const end = Math.max(0, Math.min(top, el.scrollHeight - el.clientHeight));
      // A window other windows cover: Chrome pauses smooth scrolling, so it gets only part of the way.
      el.scrollTop = behavior === "smooth" && smoothStopsShort ? el.scrollTop + (end - el.scrollTop) / 3 : end;
    },
  };
  for (const child of children) child.parentElement = el;
  return el;
}

// WhatsApp Web, as Kairo met it on 2026-12-02: chats are cells of a grid's rows, the page never scrolls,
// and the chat list and the messages are panels that scroll inside it.
function whatsApp() {
  const titleA = node("SPAN", { text: "IIIT Lucknow 28", attributes: { title: "IIIT Lucknow 28" } });
  const chatA = node("DIV", { role: "gridcell", children: [titleA, node("SPAN", { text: "Pratibha: DP" }),
                                                             node("SPAN", { text: "14:35" })] });
  const remove = node("BUTTON", { label: "Delete chat" });  // a control inside a chat (seen on hover)
  const chatB = node("DIV", { role: "gridcell", children: [node("SPAN", { text: "Class Announcements" }),
                                                             node("SPAN", { text: "pay the fees by Friday" }), remove] });
  const chatList = node("DIV", { role: "grid", label: "Chat list", box: { left: 0, top: 100, width: 400, height: 800 },
                                 scroll: { height: 5000, client: 800, top: 0 },
                                 children: [node("DIV", { role: "row", children: [chatA] }),
                                            node("DIV", { role: "row", children: [chatB] }),
                                            node("DIV", { role: "row" })] });  // an empty row: no words
  const messages = node("DIV", { label: "Messages", box: { left: 400, top: 100, width: 900, height: 800 },
                                 scroll: { height: 8000, client: 800, top: 7200 },
                                 children: [node("DIV", { role: "row", text: "Pratibha: DP questions 1 and 2" })] });
  const search = node("DIV", { role: "textbox", label: "Search or start a new chat" });
  const stray = node("DIV", { role: "listitem", text: "A list item outside any list" });
  const page = node("DIV", { children: [search, chatList, stray, messages] });
  return { page, titleA, chatA, chatB, remove, chatList, messages };
}

let pointHits = null;  // what is under the middle of an element, for elementFromPoint in an app page
let smoothStopsShort = false;  // Chrome's window is covered by another window (VS Code)

function setUpApp(page) {
  setUpPage([]);
  const all = [page, ...below(page)];
  Object.assign(globalThis.document, {
    body: { get innerText() { return page.innerText; }, appendChild: (marker) => markers.push(marker) },
    scrollingElement: { scrollTop: 0, scrollHeight: 1000 },  // the page itself never scrolls
    elementFromPoint: () => pointHits,
    querySelectorAll: (selectors) => all.filter((el) => el.matches(selectors)),
  });
  globalThis.getComputedStyle = (el) => ({ visibility: "visible", display: "block", overflowY: el.overflowY || "visible" });
}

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

  // D-48: the chats are found (only the innermost cell with words, inside the list), named by their first line.
  "whatsapp-chats-are-entries"() {
    const app = whatsApp();
    setUpApp(app.page);
    return globalThis.__kairo.snapshot(5000).elements.map(({ kind, name, more, role }) => ({ kind, name, more, role }));
  },

  // D-48: a press, a release and a click on the chat's name (WhatsApp opens a chat on the press), but never on a
  // different control in the middle of an element (a "Delete chat" button inside a row).
  async "a-click-presses-like-a-person"() {
    const app = whatsApp();
    setUpApp(app.page);
    const [chatA, chatB] = globalThis.__kairo.snapshot(5000).elements.filter((element) => element.kind === "entry");
    pointHits = app.titleA;
    const first = await globalThis.__kairo.click(chatA.ref, sortedKeys(globalThis.__kairo.describe(chatA.ref).element));
    pointHits = app.remove;
    const second = await globalThis.__kairo.click(chatB.ref, sortedKeys(globalThis.__kairo.describe(chatB.ref).element));
    return { first, second, on_the_name: app.titleA.events, on_the_row: app.chatB.events, on_delete: app.remove.events };
  },

  // D-48: the page never moves, so the biggest panel scrolls (the messages); with a chat, the chat list.
  async "scroll-a-panel-inside-an-app"() {
    const app = whatsApp();
    setUpApp(app.page);
    const chat = globalThis.__kairo.snapshot(5000).elements.find((element) => element.kind === "entry");
    const messages = await globalThis.__kairo.scroll("up");
    const list = await globalThis.__kairo.scroll("down", chat.ref);
    return { messages, messages_at: app.messages.scrollTop, list, list_at: app.chatList.scrollTop };
  },

  // 2026-12-02: with VS Code in front, a smooth scroll moved nothing, or a third of the way. Kairo jumps the rest.
  async "a-covered-window-still-scrolls"() {
    const app = whatsApp();
    setUpApp(app.page);
    smoothStopsShort = true;
    const up = await globalThis.__kairo.scroll("up");
    const up_at = app.messages.scrollTop;
    const bottom = await globalThis.__kairo.scroll("bottom");
    return { up, up_at, bottom, bottom_at: app.messages.scrollTop };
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
