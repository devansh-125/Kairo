// The extension's page: the name Kairo uses for this profile, website access, "act as a person" (D-44),
// the connection, and the version. Kairo's AI can never reach this page: it works only in web tabs.
const WEBSITES = { origins: ["http://*/*", "https://*/*"] };
const PERSON_SWITCH = "actAsPerson";  // Kairo's own switch (D-44); background.js checks it before every use
const nameBox = document.getElementById("name");
const websites = document.getElementById("websites");
const person = document.getElementById("person");
const statusPill = document.getElementById("status");
const statusText = document.getElementById("statusText");
const saved = document.getElementById("saved");
const note = document.getElementById("note");

async function show() {
  const stored = await chrome.storage.local.get(["name", PERSON_SWITCH]);
  if (document.activeElement !== nameBox) nameBox.value = stored.name || "";
  websites.checked = await chrome.permissions.contains(WEBSITES);
  person.checked = stored[PERSON_SWITCH] === true;
  const { status } = await chrome.storage.session.get("status");
  statusText.textContent = status ||
    "Not connected to the Kairo app on this PC yet. Install Kairo and run its browser setup once.";
  statusPill.dataset.state = status && status.startsWith("Connected") ? "on" : "off";
}

function tell(text) {
  note.textContent = text;
  note.hidden = !text;
}

document.getElementById("save").addEventListener("click", async () => {
  await chrome.storage.local.set({ name: nameBox.value.trim() });
  saved.classList.remove("show");
  void saved.offsetWidth;  // start the "Saved" pop again, even on a second click
  saved.classList.add("show");
});

// Chrome only shows its permission question after a click, so the switch asks, and says what Chrome answered.
websites.addEventListener("change", async () => {
  tell("");
  try {
    if (websites.checked && !(await chrome.permissions.request(WEBSITES))) {
      tell("Chrome did not allow it, so Kairo still cannot open web pages in this profile.");
    } else if (!websites.checked) {
      await chrome.permissions.remove(WEBSITES);
    }
  } catch (error) {
    tell(`Chrome said: ${error.message}`);
  }
  show();
});

// Only this click turns "act as a person" on or off (D-44).
person.addEventListener("change", async () => {
  tell("");
  await chrome.storage.local.set({ [PERSON_SWITCH]: person.checked });
  show();
});

// The version Chrome is running now. Kairo's files on this PC may be newer: the button loads them,
// like the reload arrow in chrome://extensions (Chrome closes this page while Kairo restarts).
document.getElementById("version").textContent = `Running version ${chrome.runtime.getManifest().version}.`;
document.getElementById("reload").addEventListener("click", () => chrome.runtime.reload());

chrome.storage.onChanged.addListener(show);
show();
