// Kairo's page tools (D-36). background.js injects this file into a tab of the purple "Kairo" group.
// It runs in the extension's own private world: the page's scripts can neither see nor change it.
// It only describes the page and does exactly one click or one typing at a time. Every rule about
// WHAT may be clicked or typed lives in Kairo's own code (agent/web_rules.py), never here.
(() => {
  // A page opened before the extension was updated may still hold the old tools: replace them.
  const VERSION = 11;
  if (globalThis.__kairo && globalThis.__kairo.version === VERSION) return;

  // A random attribute name for each page, so a page cannot plant fake element numbers in advance.
  const REF = "data-kairo-" + crypto.randomUUID().slice(0, 8);
  const SELECTOR = [
    "a[href]", "button", "input", "textarea", "select", "[contenteditable='true']", "[contenteditable='']",
    "[role='button']", "[role='link']", "[role='tab']", "[role='menuitem']", "[role='checkbox']",
    "[role='option']", "[role='searchbox']", "[role='textbox']",
  ].join(",");
  // An entry in an app's list that a person clicks to open it: a chat in WhatsApp, an email in Gmail (D-48).
  // WhatsApp's chats are rows of a grid, not buttons or links, so before these Kairo could not open a chat.
  const ENTRIES = ["[role='row']", "[role='gridcell']", "[role='listitem']", "[role='treeitem']"].join(",");
  const LISTS = ["[role='grid']", "[role='treegrid']", "[role='list']", "[role='listbox']", "[role='tree']",
                 "[role='rowgroup']"].join(",");
  const MAX_ELEMENTS = 250;
  // How long a player may take to go full screen. YouTube once took longer than 1.5 s (DEVLOG 2026-12-01).
  const FULLSCREEN_WAIT_MS = 4000;
  let next = 1;

  function visible(el) {
    const box = el.getBoundingClientRect();
    if (box.width <= 0 || box.height <= 0) return false;
    const style = getComputedStyle(el);
    return style.visibility !== "hidden" && style.display !== "none" && !el.closest("[aria-hidden='true']");
  }

  // Cut by whole characters (Array.from), never inside an emoji: half an emoji cannot travel through
  // Chrome's messages, so it would come back changed and the element would never match again.
  function clean(value, max = 100) {
    return Array.from(String(value || "").replace(/\s+/g, " ").trim()).slice(0, max).join("");
  }

  // The same element description, whatever the order of its keys. Chrome's Native Messaging sorts the
  // keys of every message, so the copy Kairo sends back is never in the order describe() made it.
  function canonical(value) {
    if (Array.isArray(value)) return value.map(canonical);
    if (value && typeof value === "object") {
      return Object.fromEntries(Object.keys(value).sort().map((key) => [key, canonical(value[key])]));
    }
    return value;
  }

  function same(first, second) {
    return JSON.stringify(canonical(first)) === JSON.stringify(canonical(second));
  }

  function labelOf(el) {
    if (el.labels && el.labels.length) return clean([...el.labels].map((label) => label.innerText).join(" "));
    const ids = el.getAttribute("aria-labelledby");
    if (!ids) return "";
    return clean(ids.split(/\s+/).map((id) => (document.getElementById(id) || {}).innerText || "").join(" "));
  }

  function isEntry(el) {
    return !!(el.matches && el.matches(ENTRIES)) && !(el.matches && el.matches(SELECTOR));
  }

  // The words of an entry, line by line: its first line is its name (a chat's name), the rest is a preview.
  function linesOf(el) {
    return String(el.innerText || "").split("\n").map((line) => clean(line)).filter(Boolean);
  }

  // Only the innermost entry with words, inside a real list: a row around a cell is the same chat twice.
  function wantedEntry(el) {
    if (!el.closest(LISTS) || !linesOf(el).length) return false;
    return ![...el.querySelectorAll(ENTRIES)].some((inner) => visible(inner) && linesOf(inner).length);
  }

  function kindOf(el) {
    if (isEntry(el)) return "entry";
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute("type") || "").toLowerCase();
    if (tag === "a" && /^https?:/i.test(el.href) && !(el.getAttribute("href") || "").startsWith("#")) return "link";
    if (tag === "input") {
      if (["submit", "button", "reset", "image"].includes(type)) return "button";
      if (["checkbox", "radio"].includes(type)) return "checkbox";
      return "field";
    }
    if (tag === "textarea" || el.isContentEditable || ["searchbox", "textbox"].includes(el.getAttribute("role"))) return "field";
    if (tag === "select") return "select";
    if (el.getAttribute("role") === "checkbox") return "checkbox";
    return "button";  // a button, or something that acts like one (role="link" without an address, too)
  }

  function formOf(el) {
    const form = el.form || el.closest("form");
    if (!form) return null;
    const fields = [...form.querySelectorAll("input, textarea")];
    const textTypes = ["", "text", "search", "email", "tel", "url"];
    return {
      role: form.getAttribute("role") || "",
      action: form.getAttribute("action") ? form.action : "",
      text_fields: fields.filter((f) => f.tagName === "TEXTAREA" || textTypes.includes((f.getAttribute("type") || "").toLowerCase())).length,
      has_password: fields.some((f) => (f.getAttribute("type") || "").toLowerCase() === "password"),
    };
  }

  function submits(el) {
    if (!el.form) return false;
    const type = (el.getAttribute("type") || "").toLowerCase();
    if (el.tagName === "BUTTON") return type === "" || type === "submit";
    return el.tagName === "INPUT" && (type === "submit" || type === "image");
  }

  // What a person would see: never the text already inside a field (it may be private).
  function describe(el, ref) {
    const kind = kindOf(el);
    const image = el.querySelector && el.querySelector("img[alt]");
    const shown = kind === "field" ? "" : (el.innerText || (el.tagName === "INPUT" ? el.value : "") || (image ? image.alt : ""));
    // An entry's name is its first line ("IIIT Lucknow 28"); its preview ("Pratibha: DP") is kept apart, so
    // Kairo's rules judge the chat's name, never the words of its last message ("pay the fees").
    const lines = kind === "entry" ? linesOf(el) : [];
    const element = {
      ref, kind, tag: el.tagName.toLowerCase(),
      name: clean(el.getAttribute("aria-label") || (kind === "entry" ? lines[0] : shown)),
      more: clean(lines.slice(1).join(" · "), 120),
      label: labelOf(el),
      placeholder: clean(el.getAttribute("placeholder")),
      title: clean(el.getAttribute("title")),
      role: el.getAttribute("role") || "",
    };
    if (kind === "link") element.href = el.href;
    if (kind === "field") {
      element.type = el.tagName === "TEXTAREA" ? "textarea" : el.isContentEditable ? "editable"
        : (el.getAttribute("type") || "text").toLowerCase();
      element.field_name = el.getAttribute("name") || "";
      element.field_id = el.id || "";
      element.autocomplete = el.getAttribute("autocomplete") || "";
    }
    const form = formOf(el);
    if (form) element.form = form;
    if (submits(el)) element.submits = true;
    for (const key of Object.keys(element)) if (element[key] === "") delete element[key];
    return element;
  }

  function signals() {
    const inputs = [...document.querySelectorAll("input")].filter(visible);
    const words = (i) => [i.name, i.id, i.placeholder, i.getAttribute("aria-label"), i.autocomplete].join(" ");
    return {
      password_field: inputs.some((i) => (i.getAttribute("type") || "").toLowerCase() === "password"),
      code_field: inputs.some((i) => /one-time-code|\botp\b|one.?time|verification code|2fa|passcode/i.test(words(i))),
      captcha: !!document.querySelector("iframe[src*='recaptcha'], iframe[src*='hcaptcha'], iframe[src*='turnstile'], .g-recaptcha, .h-captcha"),
    };
  }

  function snapshot(maxText) {
    const elements = [];
    for (const el of document.querySelectorAll(SELECTOR + "," + ENTRIES)) {
      if (elements.length >= MAX_ELEMENTS) break;
      if (!visible(el) || (isEntry(el) && !wantedEntry(el))) continue;
      let ref = el.getAttribute(REF);
      if (!ref) {
        ref = "e" + next++;
        el.setAttribute(REF, ref);
      }
      elements.push(describe(el, ref));
    }
    const text = (document.body ? document.body.innerText : "").replace(/[ \t]+/g, " ").replace(/\n\s*\n+/g, "\n");
    return { url: location.href, title: document.title, text: text.slice(0, maxText), more_text: text.length > maxText,
             elements, signals: signals() };
  }

  // Exactly one element with this number, and it must still look the same as when Kairo checked it.
  function find(ref, expected) {
    const found = document.querySelectorAll(`[${REF}="${CSS.escape(ref)}"]`);
    if (found.length !== 1) throw new Error("That element is not on the page any more. Read the page again.");
    const el = found[0];
    if (expected && !same(describe(el, ref), expected)) {
      throw new Error("The page changed since Kairo looked at it. Read the page again.");
    }
    return el;
  }

  // ---------- You watch each step, like a person doing it (D-39) ----------

  const SCROLL_MS = 350;        // you see the page scroll to the element
  const SETTLE_MAX_MS = 1500;   // a long smooth scroll may still be moving: wait up to this long for it to stop
  const POINT_MS = 450;         // you see the purple box around what Kairo is about to click or type into
  const KEY_MS = 35;            // between typed letters, like a fast typist
  const TYPING_MAX_MS = 1500;   // a long text is typed in bigger pieces, so it never takes longer than this

  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  // A purple box around the element, on top of the page. It never catches a click itself.
  function point(el) {
    const box = el.getBoundingClientRect();
    const marker = document.createElement("div");
    marker.setAttribute("aria-hidden", "true");
    Object.assign(marker.style, {
      position: "fixed", left: `${box.left - 4}px`, top: `${box.top - 4}px`, width: `${box.width + 8}px`,
      height: `${box.height + 8}px`, border: "3px solid #8b5cf6", borderRadius: "8px",
      boxShadow: "0 0 0 6px rgba(139, 92, 246, 0.3)", pointerEvents: "none", zIndex: "2147483647",
      transition: "opacity 0.3s",
    });
    (document.body || document.documentElement).appendChild(marker);
    return () => {
      marker.style.opacity = "0";
      setTimeout(() => marker.remove(), 300);
    };
  }

  // Scroll to the element and point at it, so you see it. Then check it AGAIN, right before acting:
  // the page may have changed while you watched.
  async function reach(ref, expected) {
    find(ref, expected).scrollIntoView({ block: "center", behavior: "smooth" });
    await wait(SCROLL_MS);
    const unpoint = point(find(ref, expected));
    await wait(POINT_MS);
    try {
      return { el: find(ref, expected), unpoint };
    } catch (error) {
      unpoint();
      throw error;
    }
  }

  async function click(ref, expected) {
    const { el, unpoint } = await reach(ref, expected);
    press(el);
    unpoint();
    return { done: true };
  }

  // Press, release, click: what a mouse does, on whatever part of the element is under its middle (the chat's
  // name inside a WhatsApp row, the icon inside a button). WhatsApp opens a chat on the PRESS, and an app's
  // handler often sits on an inner part, which a click on the outer element never reaches (D-48).
  function press(el) {
    const box = el.getBoundingClientRect();
    const x = box.left + box.width / 2;
    const y = box.top + box.height / 2;
    const under = document.elementFromPoint(x, y);
    // Never a DIFFERENT control inside it (a "Delete" icon in the middle of a row): Kairo checked el, not that.
    const control = under && under.closest ? under.closest(SELECTOR) : null;
    const target = under && el.contains(under) && (!control || control === el || !el.contains(control)) ? under : el;
    const mouse = { bubbles: true, cancelable: true, composed: true, clientX: x, clientY: y, button: 0 };
    const pointer = { ...mouse, pointerType: "mouse", isPrimary: true };
    target.dispatchEvent(new PointerEvent("pointerdown", { ...pointer, buttons: 1 }));
    target.dispatchEvent(new MouseEvent("mousedown", { ...mouse, buttons: 1 }));
    target.dispatchEvent(new PointerEvent("pointerup", { ...pointer, buttons: 0 }));
    target.dispatchEvent(new MouseEvent("mouseup", { ...mouse, buttons: 0 }));
    target.click();
  }

  async function type(ref, text, enter, expected) {
    const { el, unpoint } = await reach(ref, expected);
    el.focus();
    await typeVisibly(el, text);
    unpoint();
    if (enter) pressEnter(el);
    return { done: true };
  }

  // Letter by letter, so you see it typed (and search boxes show their suggestions).
  async function typeVisibly(el, text) {
    const letters = Array.from(text);
    const steps = Math.min(letters.length, Math.floor(TYPING_MAX_MS / KEY_MS));
    const size = Math.ceil(letters.length / steps);
    if (el.isContentEditable) {
      document.execCommand("selectAll", false);
      document.execCommand("delete", false);
    }
    const prototype = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setValue = Object.getOwnPropertyDescriptor(prototype, "value").set;
    for (let start = 0; start < letters.length; start += size) {
      if (el.isContentEditable) {
        document.execCommand("insertText", false, letters.slice(start, start + size).join(""));  // chat boxes hear real typing
      } else {
        setValue.call(el, letters.slice(0, start + size).join(""));  // so React and others notice
        el.dispatchEvent(new Event("input", { bubbles: true }));
      }
      await wait(KEY_MS);
    }
    if (!el.isContentEditable) el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function pressEnter(el) {
    const keys = { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true };
    const handled = !el.dispatchEvent(new KeyboardEvent("keydown", keys));
    el.dispatchEvent(new KeyboardEvent("keyup", keys));
    const form = el.form || el.closest("form");
    if (!handled && form) form.requestSubmit();
  }

  // ---------- The video or song on the page (D-39) ----------

  const PLAY_WAIT_MS = 5000;

  // The one that is playing; otherwise the biggest video on the page (YouTube's player); otherwise any sound.
  function mainMedia() {
    const all = [...document.querySelectorAll("video, audio")];
    const playing = all.find((media) => !media.paused && !media.ended);
    if (playing) return playing;
    const area = (media) => { const box = media.getBoundingClientRect(); return box.width * box.height; };
    return all.sort((first, second) => area(second) - area(first))[0] || null;
  }

  function stateOf(media) {
    return {
      playing: !media.paused && !media.ended, muted: media.muted, time: Math.round(media.currentTime),
      duration: Number.isFinite(media.duration) ? Math.round(media.duration) : null,
      fullscreen: Boolean(document.fullscreenElement), picture_in_picture: document.pictureInPictureElement === media,
      speed: media.playbackRate,
    };
  }

  // ---------- What Chrome lets only a PERSON start (D-41) ----------
  // Full screen, picture-in-picture and sound on a page nobody clicked need a real click or key press just
  // before ("user activation"). Kairo's script clicks are not real, so Chrome refuses them. Then the page
  // answers { needs_person } and background.js gives Chrome one real moment through its debugger, and asks again.

  class NeedsPerson extends Error {}

  function aPersonJustActed() {
    return Boolean(navigator.userActivation && navigator.userActivation.isActive);
  }

  async function play(media) {
    let timer;
    const waited = new Promise((resolve) => { timer = setTimeout(resolve, PLAY_WAIT_MS); });
    const started = media.play();
    started.catch(() => {});  // if it fails after the 5 seconds, nobody is waiting for it any more
    try {
      await Promise.race([started, waited]);  // a slow video: report how it is after 5 seconds
    } catch (error) {
      if (error && error.name === "NotAllowedError") {
        throw new NeedsPerson("Chrome lets only a person start the sound on a page nobody has clicked yet.");
      }
      throw error;
    } finally {
      clearTimeout(timer);
    }
  }

  async function until(check, ms) {
    const end = Date.now() + ms;
    while (!check() && Date.now() < end) await wait(50);
  }

  // The player's own Full screen button (YouTube: "Full screen (f)"), the nearest one around the video, so the
  // player keeps its controls in full screen. None: the video itself goes full screen.
  function fullscreenButton(media) {
    let around = media.parentElement;
    for (let level = 0; around && level < 8; level += 1, around = around.parentElement) {
      for (const button of around.querySelectorAll("button, [role='button']")) {
        const words = ["aria-label", "title", "data-title-no-tooltip"].map((name) => button.getAttribute(name) || "").join(" ");
        if (/full ?screen/i.test(words) && !/exit/i.test(words)) return button;
      }
    }
    return null;
  }

  async function fullscreen(media) {
    if (document.fullscreenElement) return;
    if (!aPersonJustActed()) throw new NeedsPerson("Chrome lets only a person turn on full screen.");
    const button = fullscreenButton(media);
    if (button) button.click();
    else await media.requestFullscreen();
    await until(() => document.fullscreenElement, FULLSCREEN_WAIT_MS);
    if (!document.fullscreenElement) throw new Error("The page did not go full screen. The user can press F.");
  }

  async function pictureInPicture(media) {
    if (document.pictureInPictureElement === media) return;
    if (media.tagName !== "VIDEO") throw new Error("Picture-in-picture works only for a video, not a song.");
    if (!aPersonJustActed()) throw new NeedsPerson("Chrome lets only a person start picture-in-picture.");
    await media.requestPictureInPicture();
  }

  async function media(action, seconds, speed) {
    const found = mainMedia();
    if (!found) throw new Error("There is no video or song on this page. Open the video's page first.");
    const end = Number.isFinite(found.duration) ? found.duration : Infinity;
    try {
      if (action === "play") await play(found);
      else if (action === "pause") found.pause();
      else if (action === "forward") found.currentTime = Math.min(end, found.currentTime + seconds);
      else if (action === "back") found.currentTime = Math.max(0, found.currentTime - seconds);
      else if (action === "restart") { found.currentTime = 0; await play(found); }
      else if (action === "mute") found.muted = true;
      else if (action === "unmute") found.muted = false;
      else if (action === "speed") found.playbackRate = speed;
      else if (action === "fullscreen") await fullscreen(found);
      else if (action === "exit_fullscreen") { if (document.fullscreenElement) await document.exitFullscreen(); }
      else if (action === "picture_in_picture") await pictureInPicture(found);
      else if (action === "exit_picture_in_picture") {
        if (document.pictureInPictureElement) await document.exitPictureInPicture();
      } else throw new Error("Unknown media action: " + action);
    } catch (error) {
      if (error instanceof NeedsPerson) return { needs_person: true, why: error.message };
      throw error;
    }
    return stateOf(found);
  }

  // ---------- A real click needs a point on the screen (D-41) ----------

  // Where a person would click the element: its middle, in CSS pixels of the visible page. Refused if
  // something else covers that point (a pop-up, a cookie banner): a real click would land on THAT instead.
  async function aim(ref, expected) {
    const { el, unpoint } = await reach(ref, expected);
    const box = el.getBoundingClientRect();
    const x = Math.round(box.left + box.width / 2);
    const y = Math.round(box.top + box.height / 2);
    const top = document.elementFromPoint(x, y);
    unpoint();
    if (!top || (top !== el && !el.contains(top))) {
      throw new Error("Something covers that element on the page (a pop-up or a banner), so a real click would " +
                      "hit that instead. Read the page again and close it first.");
    }
    return { x, y };
  }

  // ---------- Scrolling, like a person with the mouse wheel ----------

  // What scrolls: the page itself, or, in apps like WhatsApp and Gmail where the page never moves, a panel
  // inside it (the chat list, the messages). With an element (ref): the panel that holds it (D-48).
  function scrolls(el) {
    if (!el || el.scrollHeight <= el.clientHeight + 10) return false;
    return /(auto|scroll|overlay)/.test(getComputedStyle(el).overflowY || "") && visible(el);
  }

  function scrollArea(ref) {
    const page = document.scrollingElement || document.documentElement;
    if (ref) {
      for (let el = find(ref); el; el = el.parentElement) {
        if (el === page) break;
        if (scrolls(el)) return el;
      }
      return page;
    }
    if (page.scrollHeight > window.innerHeight + 10) return page;
    let biggest = null;
    let biggestSize = 0;
    for (const el of document.querySelectorAll("*")) {
      if (el.scrollHeight <= el.clientHeight + 10 || !scrolls(el)) continue;
      const box = el.getBoundingClientRect();
      if (box.width * box.height > biggestSize) [biggest, biggestSize] = [el, box.width * box.height];
    }
    return biggest || page;
  }

  async function scroll(direction, ref) {
    const page = document.scrollingElement || document.documentElement;
    const area = scrollArea(ref);
    const height = area === page ? window.innerHeight : area.clientHeight;
    const step = height * 0.8;
    const targets = { down: area.scrollTop + step, up: area.scrollTop - step, top: 0, bottom: area.scrollHeight };
    if (!(direction in targets)) throw new Error("Unknown direction: " + direction);
    const before = area.scrollTop;
    (area === page ? window : area).scrollTo({ top: targets[direction], behavior: "smooth" });
    await wait(SCROLL_MS + 250);
    // A long smooth scroll ("bottom" of a long chat list) takes longer: wait until it has stood still for 0.3 s.
    for (let waited = 0, still = 0, last = area.scrollTop; still < 3 && waited < SETTLE_MAX_MS; waited += 100) {
      await wait(100);
      still = area.scrollTop === last ? still + 1 : 0;
      last = area.scrollTop;
    }
    // Chrome pauses smooth scrolling in a window that other windows cover (2026-12-02: nothing, or only half, moved
    // while VS Code was in front). If it stopped short, jump the rest at once ("bottom": the end as it is now).
    const end = direction === "bottom" ? area.scrollHeight : targets[direction];
    const target = Math.max(0, Math.min(end, area.scrollHeight - height));
    if (Math.abs(area.scrollTop - target) > 2) {
      (area === page ? window : area).scrollTo({ top: target, behavior: "instant" });
      await wait(100);
    }
    // "At the end" within an eighth of a screen: WhatsApp stopped 107 px short of its very bottom (2026-12-02),
    // with the newest messages already in view.
    const near = Math.max(2, height / 8);
    const label = area === page ? "the page" : clean(area.getAttribute("aria-label") || "", 60) || "a panel of the page";
    return { at_top: area.scrollTop <= near, at_bottom: area.scrollTop + height >= area.scrollHeight - near,
             area: label, moved: Math.round(area.scrollTop - before) };  // moved 0: nothing moved (at the end already)
  }

  function safely(job) {
    try {
      return job();
    } catch (error) {
      return { error: String(error && error.message || error) };
    }
  }

  async function safelyLater(job) {
    try {
      return await job();
    } catch (error) {
      return { error: String(error && error.message || error) };
    }
  }

  globalThis.__kairo = {
    version: VERSION,
    snapshot: (maxText) => safely(() => snapshot(maxText)),
    describe: (ref) => safely(() => ({ element: describe(find(ref), ref), url: location.href, title: document.title })),
    click: (ref, expected) => safelyLater(() => click(ref, expected)),
    type: (ref, text, enter, expected) => safelyLater(() => type(ref, text, enter, expected)),
    media: (action, seconds, speed) => safelyLater(() => media(action, seconds, speed)),
    aim: (ref, expected) => safelyLater(() => aim(ref, expected)),
    scroll: (direction, ref) => safelyLater(() => scroll(direction, ref)),
  };
})();
