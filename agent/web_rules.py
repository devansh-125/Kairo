"""Kairo's rules for the web: which pages it may open, which clicks and fields need me (D-37).

Layer 3 (safety). Plain functions with no browser in them, so every rule is unit-tested.
- Only real web pages (http/https), never local files, scripts, the browser's own pages,
  this laptop or my home network, and never a link with a password inside it.
- Bank, payment, trading, crypto and password-manager sites are blocked (BLOCKED_SITES).
- A click is "buy" (never), "sensitive" (it sends, posts, deletes, logs in or submits a form as me)
  or "normal". A sensitive click that deletes needs my card; any other waits a countdown I can
  cancel (D-64). A field is "secret" (never typed: passwords, codes, cards), "search" or "text".
- Reading a trusted page (TRUSTED_HOSTS in config.py) does not make the chat private (D-38).
The element descriptions come from the Kairo extension (browser_extension/page.js).
Tests: BR-03, BR-04, BR-07, BR-10, BR-11, BR-25, BR-26 in TEST_CASES.md.
"""

import ipaddress
import re
from typing import Any
from urllib.parse import unquote, urlsplit

from config import TRUSTED_HOSTS

# Never opened, whatever the reason: money and passwords. A site and all its subdomains.
BLOCKED_SITES = frozenset({
    # banks (India first, then a few big ones elsewhere)
    "sbi.co.in", "onlinesbi.sbi", "onlinesbi.com", "sbi", "hdfcbank.com", "icicibank.com", "axisbank.com",
    "kotak.com", "kotakbank.com", "pnbindia.in", "netpnb.com", "bankofbaroda.in", "bobibanking.com",
    "canarabank.com", "unionbankofindia.co.in", "idfcfirstbank.com", "yesbank.in", "indusind.com",
    "federalbank.co.in", "aubank.in", "rblbank.com", "idbibank.in", "bankofindia.co.in", "indianbank.in",
    "centralbankofindia.co.in", "iob.in", "ucobank.com", "bandhanbank.com", "dbs.com", "hsbc.co.in",
    "sc.com", "citi.com", "chase.com", "bankofamerica.com", "wellsfargo.com",
    # payments and wallets
    "paytm.com", "paytm.in", "phonepe.com", "pay.google.com", "paypal.com", "razorpay.com", "rzp.io",
    "payu.in", "cashfree.com", "stripe.com", "billdesk.com", "ccavenue.com", "mobikwik.com",
    "amazonpay.in", "cred.club", "bhimupi.org.in", "npci.org.in", "wise.com", "revolut.com",
    # trading and crypto
    "zerodha.com", "groww.in", "upstox.com", "angelone.in", "5paisa.com", "dhan.co", "wazirx.com",
    "coindcx.com", "coinswitch.co", "binance.com", "coinbase.com", "kraken.com",
    # password managers
    "passwords.google.com", "1password.com", "bitwarden.com", "lastpass.com", "dashlane.com",
    "keepersecurity.com", "nordpass.com",
})

# Two-part endings, so "mail.iiitl.ac.in" is the site "iiitl.ac.in", not "ac.in".
TWO_PART_ENDINGS = {"co.in", "ac.in", "gov.in", "org.in", "net.in", "edu.in", "res.in", "nic.in",
                    "co.uk", "ac.uk", "org.uk", "com.au", "co.jp", "co.nz", "com.br", "com.sg"}

BUY_WORDS = re.compile(r"\b(buy|buy now|place (your )?order|pay|pay now|proceed to pay|make payment|checkout|"
                       r"check out|purchase|complete (your )?purchase|confirm (and|&) pay|subscribe (and|&) pay)\b", re.IGNORECASE)
SENSITIVE_WORDS = re.compile(r"\b(send|post|publish|share|tweet|reply|comment|submit|delete|remove|discard|"
                             r"sign in|signin|log ?in|sign up|signup|register|subscribe|unsubscribe|follow|"
                             r"connect|apply|upload|accept|invite|transfer|confirm|save( changes)?|like|"
                             r"block|report|unfriend|archive|forward)\b", re.IGNORECASE)
# A sensitive click that deletes something keeps its card (D-64); every other one gets the countdown.
DELETE_WORDS = re.compile(r"\b(delete|remove|discard|erase|unfriend|clear (all|chat|history|everything)|"
                          r"empty (trash|bin)|move to (trash|bin)|trash)\b", re.IGNORECASE)
SECRET_AUTOCOMPLETE = {"current-password", "new-password", "one-time-code", "cc-number", "cc-csc", "cc-exp",
                       "cc-exp-month", "cc-exp-year"}
SECRET_WORDS = re.compile(r"pass(word|code|phrase)?\b|passwd|\botp\b|one.?time|verification code|security code|"
                          r"\b2fa\b|\bpin\b|\bcvv\b|\bcvc\b|card ?number|\bupi pin\b|aadhaa?r|captcha", re.IGNORECASE)
SEARCH_NAMES = {"q", "query", "search", "search_query", "s", "k", "keyword", "keywords", "text"}

# Addresses that send the browser on to ANOTHER address written inside them (google.com/url?q=...,
# youtube.com/redirect?q=..., google.com/amp/s/...). Through one, a trusted site could carry text anywhere.
REDIRECT_PATH = re.compile(r"^/(url|redirect|link|out|away|amp|aclk|imgres|interstitial|goto)\b", re.IGNORECASE)


class WebRuleError(ValueError):
    """A page, click or field Kairo refuses. The message is written for the model."""


def check_url(url: Any) -> str:
    """The page's host, if Kairo may open it. Otherwise WebRuleError with the reason."""
    if not isinstance(url, str) or not url.strip():
        raise WebRuleError("Give a full web address, like https://www.youtube.com.")
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in ("http", "https"):
        raise WebRuleError(f"Refused: {url} is not a web page. Kairo only opens http and https addresses.")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise WebRuleError(f"Refused: {url} has no website in it.")
    if parts.username or parts.password:
        raise WebRuleError("Refused: the address has a name or password inside it. Kairo never sends logins in a link.")
    if _is_this_laptop_or_home_network(host):
        raise WebRuleError(f"Refused: {host} is this laptop or your home network, not a website.")
    if is_blocked(host):
        raise WebRuleError(f"Refused: {host} is a bank, payment, trading or password site. Kairo never opens those.")
    return host


def is_blocked(host: str) -> bool:
    """A blocked site, or any subdomain of one (netbanking.hdfcbank.com)."""
    host = host.rstrip(".").lower()
    return any(host == site or host.endswith("." + site) for site in BLOCKED_SITES)


def site_of(host: str) -> str:
    """The site a host belongs to: "www.youtube.com" and "m.youtube.com" are both "youtube.com"."""
    labels = host.rstrip(".").lower().split(".")
    if _is_ip(host) or len(labels) <= 2:
        return host.lower()
    keep = 3 if ".".join(labels[-2:]) in TWO_PART_ENDINGS else 2
    return ".".join(labels[-keep:])


def is_trusted(url: str) -> bool:
    """A page on a trusted host (config.TRUSTED_HOSTS) that does not pass the browser on to another address."""
    return is_trusted_host(_host(url)) and not carries_an_address(url)


def is_trusted_host(host: str) -> bool:
    """Exactly one of the trusted hosts: "www.google.com" is, "mail.google.com" is not."""
    return host.rstrip(".").lower() in TRUSTED_HOSTS


def carries_an_address(url: str) -> bool:
    """True if a web address hides inside this one (a redirect), even when written with %-codes."""
    parts = urlsplit(url.strip())
    rest = f"{parts.path}?{parts.query}#{parts.fragment}"
    for _ in range(3):  # %253A -> %3A -> ":"
        rest = unquote(rest)
    rest = rest.lower()
    return bool(REDIRECT_PATH.match(parts.path) or "://" in rest or "www." in rest)


def is_home_page(url: str) -> bool:
    """A site's bare front page, like https://github.com/: nothing after the name, so no text can ride along.
    Only the site itself or its www., so a made-up subdomain (my-text.evil.com) cannot carry text either."""
    parts = urlsplit(url.strip())
    host = _host(url)
    try:
        port = parts.port
    except ValueError:
        return False
    return (parts.path in ("", "/") and not parts.query and not parts.fragment and port is None
            and not _is_ip(host) and host in (site_of(host), "www." + site_of(host)))


def classify_click(element: dict[str, Any]) -> str:
    """"buy" (never), "sensitive" (needs a card) or "normal". `element` comes from the extension.

    A link only goes to another page (where it goes is checked separately, with check_url), so its
    words never count: a video called "Pay Day" or "Songs like this" is not buying or liking."""
    if element.get("kind") == "link":
        return "normal"
    words = _words(element)
    if BUY_WORDS.search(words):
        return "buy"
    if SENSITIVE_WORDS.search(words):
        return "sensitive"
    if element.get("submits") and not is_search_form(element.get("form") or {}):
        return "sensitive"  # a submit button of a form that is not a search: it sends what was typed
    return "normal"


def click_deletes(element: dict[str, Any]) -> bool:
    """A button that deletes or removes something (D-64): the only kind of click that still needs my card."""
    return element.get("kind") != "link" and bool(DELETE_WORDS.search(_words(element)))


def classify_field(element: dict[str, Any]) -> str:
    """"secret" (Kairo never types it), "search" or "text"."""
    autocomplete = str(element.get("autocomplete") or "").lower().split()
    if element.get("type") == "password" or SECRET_AUTOCOMPLETE.intersection(autocomplete):
        return "secret"
    if SECRET_WORDS.search(_words(element, field=True)):
        return "secret"
    if (element.get("type") == "search" or element.get("role") == "searchbox"
            or str(element.get("field_name") or "").lower() in SEARCH_NAMES
            or "search" in _words(element, field=True).lower()
            or is_search_form(element.get("form") or {})):
        return "search"
    return "text"


def is_search_form(form: dict[str, Any]) -> bool:
    """A form that only searches: role="search", or one text field sent to a search address."""
    action = str(form.get("action") or "").lower()
    return bool(form.get("role") == "search" or
                (form.get("text_fields", 0) <= 1 and not form.get("has_password")
                 and re.search(r"search|results|/s\b|[?&]q=", action)))


def login_wall(signals: dict[str, Any]) -> str:
    """Why the user must step in on this page ("" if they need not): a login, a code or a captcha."""
    if signals.get("password_field"):
        return "This page asks for a password (a login)."
    if signals.get("code_field"):
        return "This page asks for a verification code (OTP / 2FA)."
    if signals.get("captcha"):
        return "This page shows a captcha (\"are you a robot?\")."
    return ""


# ---------- Helpers ----------


def _words(element: dict[str, Any], field: bool = False) -> str:
    """The words a person would read on the element (and, for a field, its hidden names too)."""
    keys = ["name", "label", "placeholder", "title"] + (["field_name", "field_id", "autocomplete"] if field else [])
    return " ".join(str(element.get(key) or "") for key in keys)


def _host(url: str) -> str:
    return (urlsplit(url.strip()).hostname or "").rstrip(".").lower()


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def _is_this_laptop_or_home_network(host: str) -> bool:
    if host == "localhost" or host.endswith((".localhost", ".local")):
        return True
    if not _is_ip(host):
        return False
    address = ipaddress.ip_address(host.strip("[]"))
    return address.is_private or address.is_loopback or address.is_link_local or address.is_unspecified
