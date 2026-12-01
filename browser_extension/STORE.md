# Kairo extension: Chrome Web Store listing and review notes

Everything the Chrome Web Store asks for when publishing, written down in advance. Build the upload
with `uv run python -m servers.browser_setup --package` (it leaves out the development `key` and these notes).

## Listing

- **Name:** Kairo
- **Short description (max 132 characters):** Lets Kairo, your personal AI agent, work in this Chrome profile: only in its own tab group, never typing passwords or codes.
- **Category:** Productivity
- **Language:** English
- **Detailed description:**

  Kairo is a personal AI agent that runs on your Windows PC. This extension lets the Kairo app use
  this Chrome profile for you: open a page, read it, click and type, for tasks like "play this song
  on YouTube" or "find the latest notice on my college website".

  - Kairo works only in tabs of its purple "Kairo" tab group. Your other tabs are never read or touched.
  - It never types passwords, one-time codes, PINs or card numbers. When a site needs a login or
    verification, Kairo stops and you do it yourself.
  - Sending, posting, deleting and submitting forms wait for your approval in the Kairo app.
    Bank, payment and password sites are blocked, and Kairo never buys anything.
  - It talks only to the Kairo app on your own PC (Chrome Native Messaging). Web pages and other
    extensions cannot control it.

  Requires the Kairo app for Windows.

## Single purpose

Let the Kairo desktop app open, read and act on web pages in this Chrome profile when the user asks it to.

## Permission reasons

| Permission | Why it is needed |
|---|---|
| `nativeMessaging` | The only way the extension talks to the Kairo app on the same PC. No network connection is used. |
| `tabs` | To open a page in a new tab for the user's task, and to read that tab's address and title. |
| `tabGroups` | To keep Kairo's tabs in one visible "Kairo" group, and to act only in tabs of that group. |
| `scripting` | To read the text, links and buttons of a page in Kairo's group, and to click or type there when the user asks. |
| `storage` | To remember the name the user gave this profile, the user's "Act as a person" switch, and the connection status. Locked to the extension's own pages and service worker. |
| `alarms` | To reconnect to the Kairo app once a minute if it was not running. |
| Optional host permissions (`http://*/*`, `https://*/*`) | Asked for only after the user clicks "Allow on websites" on the options page. Needed to read and act on the pages the user asks Kairo to use, which can be any website. |
| `debugger` | Chrome does not allow `debugger` as an optional permission, so it is declared, but the extension uses it ONLY while the user's own switch "Act as a person" is on (off until the user turns it on on the options page; stored where web pages and content scripts cannot reach it, `storage.local` set to trusted contexts). Chrome lets only a real person turn on full screen, start picture-in-picture or start sound on a page nobody clicked, and some buttons ignore script clicks. The extension attaches to ONE tab of Kairo's group for ONE action, sends either one user-gesture moment (`Runtime.evaluate` of the constant `0` with `userGesture: true`) or one mouse click (`Input.dispatchMouseEvent`), and detaches at once. It sends no other debugger command, and reads nothing through it. Chrome shows its "started debugging" bar meanwhile. |

- **Remote code:** No. All code is in the package.
- **externally_connectable:** declared with no IDs, so no web page or other extension can send it messages.

## Data use (the "Privacy practices" form)

- **Collected:** Website content (text, links and buttons of pages in Kairo's tab group), only while the
  user has asked Kairo for a task. No browsing history, no passwords, no form contents outside what
  the user asked Kairo to type, no analytics.
- **Where it goes:** to the Kairo app on the same PC. To answer the user, the Kairo app may send page
  text to the AI model provider the user set up (Anthropic's Claude). Nothing is sold or shared for
  advertising, and nothing is used for credit or lending decisions.
- **Certification:** the data is used only for the extension's single purpose.
- **Privacy policy:** `browser_extension/PRIVACY.md` (published at its GitHub address).

## Review notes for Google

The extension needs the Kairo Windows app to do anything; without it, the options page shows "Not
connected". To test: install Kairo (README), run `uv run python -m servers.browser_setup`, load this
extension, click its icon, name the profile and press "Allow on websites", then ask Kairo: "open
youtube and search for lofi music".

## Store assets still to make

- Screenshots, 1280x800: the options page; the purple Kairo tab group with a YouTube page; a "Your
  turn in Chrome" card in the Kairo app.
- Small promo tile, 440x280 (Kairo's purple K).

## After the first upload

1. The Web Store gives the extension its own ID. Put it in `config.py` as `CHROME_STORE_EXTENSION_ID`.
2. Run `uv run python -m servers.browser_setup` again, so the Kairo app accepts the Store version too.
