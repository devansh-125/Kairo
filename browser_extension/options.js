// The extension's settings page: the name Kairo uses for this profile, website access, and the connection.
const WEBSITES = { origins: ["http://*/*", "https://*/*"] };
const nameBox = document.getElementById("name");
const allowButton = document.getElementById("allow");
const allowedText = document.getElementById("allowed");
const statusBox = document.getElementById("status");

async function show() {
  const { name } = await chrome.storage.local.get("name");
  if (document.activeElement !== nameBox) nameBox.value = name || "";
  const allowed = await chrome.permissions.contains(WEBSITES);
  allowButton.disabled = allowed;
  allowedText.textContent = allowed ? " Allowed." : "";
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

// The version Chrome is running now. Kairo's files on this PC may be newer: the button loads them,
// like the reload arrow in chrome://extensions (Chrome closes this page while Kairo restarts).
document.getElementById("version").textContent = `Running version ${chrome.runtime.getManifest().version}.`;
document.getElementById("reload").addEventListener("click", () => chrome.runtime.reload());

chrome.storage.onChanged.addListener(show);
show();
