// The extension's settings page: the name Kairo uses for this profile, website access, and the connection.
const WEBSITES = { origins: ["http://*/*", "https://*/*"] };
const PERSON = { permissions: ["debugger"] };  // act as a person (D-41), see background.js
const nameBox = document.getElementById("name");
const allowButton = document.getElementById("allow");
const allowedText = document.getElementById("allowed");
const personButton = document.getElementById("person");
const personText = document.getElementById("personAllowed");
const statusBox = document.getElementById("status");

async function show() {
  const { name } = await chrome.storage.local.get("name");
  if (document.activeElement !== nameBox) nameBox.value = name || "";
  const allowed = await chrome.permissions.contains(WEBSITES);
  allowButton.disabled = allowed;
  allowedText.textContent = allowed ? " Allowed." : "";
  const asPerson = await chrome.permissions.contains(PERSON);
  personButton.disabled = asPerson;
  personText.textContent = asPerson ? " Allowed." : "";
  const { status } = await chrome.storage.session.get("status");
  statusBox.textContent = status ||
    "Not connected to the Kairo app on this PC yet. Install Kairo and run its browser setup once.";
}

document.getElementById("save").addEventListener("click", async () => {
  await chrome.storage.local.set({ name: nameBox.value.trim() });
  statusBox.textContent = "Saved. Reconnecting...";
  setTimeout(show, 1500);
});

// Chrome only shows its permission question after a click, so website access is asked for here, once.
allowButton.addEventListener("click", async () => {
  await chrome.permissions.request(WEBSITES);
  show();
});

// An extension older than this page cannot ask for a permission its loaded manifest does not have: say so.
personButton.addEventListener("click", async () => {
  try {
    await chrome.permissions.request(PERSON);
  } catch (error) {
    statusBox.textContent = `Chrome said: ${error.message} Press “Load the newest Kairo” below first, then Allow.`;
    return;
  }
  show();
});

// The version Chrome is running now. Kairo's files on this PC may be newer: the button loads them,
// like the reload arrow in chrome://extensions (Chrome closes this page while Kairo restarts).
document.getElementById("version").textContent = `Running version ${chrome.runtime.getManifest().version}.`;
document.getElementById("reload").addEventListener("click", () => chrome.runtime.reload());

chrome.storage.onChanged.addListener(show);
show();
