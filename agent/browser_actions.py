"""Browser cards: what Kairo shows me before a browser action, and runs only after my OK (D-37).

Layer 3 (safety). Two kinds of approval tickets (agent/approvals.py, D-25):
- "browser": one open, click or typing that needs me: a new site, an address with text in it, or typed
  text after this conversation touched private data; a click that sends, posts, deletes, logs in or
  submits a form; Enter outside a search box. prepare() asks Chrome how the element looks NOW, so a
  page that changed after Kairo asked is never clicked ("things changed", ask again).
- "browser_handoff": Kairo stops and asks ME to do something in Chrome (log in, a code, a captcha).
  Approve means "I did it", and then the chat tells Kairo to go on.
The same checks run here as in the tools (servers/browser_logic.py), so even a card made earlier never
opens a blocked site, clicks "Buy" or types into a password field.
Tests: BR-06, BR-10, BR-12, BR-13 in TEST_CASES.md.
"""

from typing import Any
from urllib.parse import urlsplit

from agent import taint, web_rules
from agent.web_rules import WebRuleError
from servers import browser_bridge

KINDS = ("open", "click", "type")
MAX_TYPED = 2000
MAX_TASK = 200


# ---------- Checks shared with the browser tools ----------


def check_page(url: str) -> str:
    """The page must still be a normal, allowed web page. Returns its host."""
    return web_rules.check_url(url)


def check_element(kind: str, element: dict[str, Any]) -> None:
    """Never click "Buy" or "Pay", never follow a link to a blocked site, never type into a secret field."""
    if kind == "click":
        if web_rules.classify_click(element) == "buy":
            raise WebRuleError(f"Refused: {words(element)} looks like buying or paying. Kairo never buys anything.")
        if element.get("kind") == "link":
            web_rules.check_url(element.get("href"))
    elif kind == "type":
        if element.get("kind") != "field":
            raise WebRuleError(f"{words(element)} is not a text box. Read the page and choose a field.")
        if web_rules.classify_field(element) == "secret":
            raise WebRuleError(f"Refused: {words(element)} is a password, code or card field. Kairo never types those. "
                               "Call browser_hand_over so the user types it in Chrome.")


def check_landing(url: str, profile: str, tab: Any) -> str:
    """Where a page ended up (after a redirect, a click or Enter). A blocked site: Kairo closes the tab."""
    host = (urlsplit(url).hostname or "").lower()
    if host and web_rules.is_blocked(host):
        browser_bridge.send(profile, "close", {"tab": tab})
        raise WebRuleError(f"Refused: the page went to {host}, a bank, payment, trading or password site. Kairo closed the tab.")
    return host


def words(element: dict[str, Any]) -> str:
    """How a person would name the element: “Send”, “Search YouTube”, a link's text."""
    name = element.get("name") or element.get("label") or element.get("placeholder") or element.get("title") or ""
    return f"“{name}”" if name else f"a {element.get('kind', 'element')}"


def short(element: dict[str, Any]) -> dict[str, Any]:
    """The parts of an element that the card shows (and that must not change before I approve)."""
    kept = {key: element[key] for key in ("kind", "name", "label", "placeholder", "href", "type") if element.get(key)}
    return kept


# ---------- "browser": one action that needs my card ----------


def prepare(arguments: dict[str, Any], _roots: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Check it again and make the plan I am shown. Changes nothing in Chrome."""
    kind = arguments.get("kind")
    if kind not in KINDS:
        raise WebRuleError("Unknown browser action.")
    why, request = str(arguments.get("why") or ""), str(arguments.get("request") or "")
    if kind == "open":
        url = str(arguments.get("url") or "").strip()
        host = web_rules.check_url(url)
        profile = browser_bridge.choose(str(arguments.get("profile") or "")).name
        exact = {"kind": kind, "profile": profile, "url": url, "why": why, "request": request}
        return exact, {"kind": kind, "profile": profile, "url": url, "site": web_rules.site_of(host), "why": why}
    tab, ref = arguments.get("tab"), arguments.get("ref")
    found = browser_bridge.send(str(arguments.get("profile") or ""), "describe", {"tab": tab, "ref": ref})
    element, page = found.get("element") or {}, str(found.get("url") or "")
    check_page(page)
    check_element(kind, element)
    exact = {"kind": kind, "profile": found["profile"], "tab": tab, "ref": ref, "why": why, "request": request,
             "expect": element, "as_person": bool(arguments.get("as_person"))}
    plan = {"kind": kind, "profile": found["profile"], "page": page, "element": short(element), "why": why,
            "as_person": exact["as_person"]}
    if kind == "type":
        text, enter = arguments.get("text"), bool(arguments.get("enter"))
        if not isinstance(text, str) or not text or len(text) > MAX_TYPED:
            raise WebRuleError(f"The text to type must be 1 to {MAX_TYPED} characters.")
        exact.update(text=text, enter=enter)
        plan.update(text=text, enter=enter)
    return exact, plan


def run(exact: dict[str, Any], _roots: Any, _ticket_id: int) -> dict[str, Any]:
    """Do exactly the approved action. The extension checks the element still looks the same."""
    kind, profile = exact["kind"], exact["profile"]
    if kind == "open":
        page = browser_bridge.send(profile, "open", {"url": exact["url"]})
    elif kind == "click":
        page = browser_bridge.send(profile, "click", {"tab": exact["tab"], "ref": exact["ref"], "expect": exact["expect"],
                                                      "as_person": bool(exact.get("as_person"))})
    else:
        page = browser_bridge.send(profile, "type", {"tab": exact["tab"], "ref": exact["ref"], "text": exact["text"],
                                                     "enter": exact["enter"], "expect": exact["expect"]})
    host = check_landing(str(page.get("url") or ""), profile, page.get("tab", exact.get("tab")))
    if host:
        taint.remember_site(exact["request"], web_rules.site_of(host))  # approved: the chat may come back here
    return {"kind": kind, "url": page.get("url", ""), "title": page.get("title", "")}


def describe(plan: dict[str, Any]) -> tuple[str, list[str], str]:
    """The card: a title, the exact plan line by line, and why Kairo asks."""
    footer = (f"Kairo asks because {plan['why']}. It never types passwords or codes, and never buys anything."
              if plan.get("why") else "Kairo never types passwords or codes, and never buys anything.")
    if plan["kind"] == "open":
        return (f"Open {plan['site']} in Chrome", [f"Address:  {plan['url']}", f"Chrome profile:  {plan['profile']}"], footer)
    element = plan["element"]
    site = web_rules.site_of(urlsplit(plan["page"]).hostname or "")
    lines = [f"Page:  {plan['page']}", f"Chrome profile:  {plan['profile']}"]
    if element.get("href"):
        lines.append(f"The link goes to:  {element['href']}")
    if plan["kind"] == "click":
        if plan.get("as_person"):
            lines.append("As a person: a real mouse click, through Chrome's debugger")
        return f"Click {words(element)} on {site}", lines, footer
    lines += ["", "Kairo will type exactly this:", *plan["text"].splitlines()]
    enter = " and press Enter" if plan["enter"] else ""
    return f"Type into {words(element)} on {site}{enter}", lines, footer


def outcome(result: dict[str, Any]) -> str:
    title = result.get("title") or result.get("url") or "the page"
    return f"Done in Chrome. The tab now shows “{title}”."


# ---------- "browser_handoff": my turn in Chrome ----------


def prepare_handoff(arguments: dict[str, Any], _roots: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Nothing to check in Chrome: the page will change while I log in, and that is fine."""
    task = " ".join(str(arguments.get("task") or "").split())
    if not task or len(task) > MAX_TASK:
        raise WebRuleError(f"Say in a few words (up to {MAX_TASK} characters) what the user should do.")
    plan = {"profile": str(arguments.get("profile") or ""), "tab": arguments.get("tab"),
            "url": str(arguments.get("url") or ""), "task": task}
    return plan, plan


def run_handoff(_exact: dict[str, Any], _roots: Any, _ticket_id: int) -> dict[str, Any]:
    return {"done": True}


def describe_handoff(plan: dict[str, Any]) -> tuple[str, list[str], str]:
    return (f"Your turn in Chrome: {plan['task']}",
            [f"Page:  {plan['url']}", f"Chrome profile:  {plan['profile']}", "",
             "Kairo has stopped here. Please do this yourself in Chrome."],
            "Kairo never types passwords, codes or card numbers. Click Approve when you have finished, and Kairo goes on.")


def outcome_handoff(_result: dict[str, Any]) -> str:
    return "You did it in Chrome, so Kairo can go on."
