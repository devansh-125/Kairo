"""Unit tests for agent/web_rules.py (D-37, D-38). Cases BR-03, BR-04, BR-07, BR-10, BR-11, BR-25, BR-26 in
docs/TEST_CASES.md."""

import pytest

from agent.web_rules import (
    WebRuleError,
    carries_an_address,
    check_url,
    classify_click,
    classify_field,
    is_blocked,
    is_home_page,
    is_trusted,
    login_wall,
    site_of,
)
from tests.fakes import button, field, link


def test_a_normal_web_page_is_allowed() -> None:
    """BR-02"""
    assert check_url("https://www.youtube.com/results?search_query=you+are+the+one") == "www.youtube.com"
    assert check_url("  http://example.com  ") == "example.com"


@pytest.mark.parametrize("url", [
    "file:///C:/Users/Acer/Documents/cv.pdf", "javascript:alert(1)", "data:text/html,<h1>hi</h1>",
    "chrome://settings", "chrome-extension://abc/options.html", "about:blank", "www.youtube.com", "",
    "https://user:secret@example.com", "http://localhost:8080", "http://app.localhost", "http://127.0.0.1",
    "http://192.168.1.1/admin", "http://10.0.0.5", "http://[::1]/", "http://printer.local", "http://0.0.0.0",
])
def test_only_real_web_pages(url: str) -> None:
    """BR-03: never local files, scripts, Chrome's own pages, this laptop, my home network, or logins in links."""
    with pytest.raises(WebRuleError):
        check_url(url)


@pytest.mark.parametrize("url", [
    "https://onlinesbi.sbi", "https://retail.onlinesbi.sbi/retail/login.htm", "https://netbanking.hdfcbank.com/x",
    "https://www.icicibank.com", "https://paytm.com", "https://www.paypal.com/in", "https://checkout.razorpay.com",
    "https://kite.zerodha.com", "https://groww.in", "https://www.binance.com", "https://passwords.google.com",
    "https://vault.bitwarden.com", "https://pay.google.com/gp/w/home",
])
def test_bank_payment_trading_and_password_sites_are_blocked(url: str) -> None:
    """BR-04: a blocked site and every subdomain of it."""
    with pytest.raises(WebRuleError, match="bank, payment, trading or password site"):
        check_url(url)


def test_lookalike_names_are_not_blocked_by_mistake() -> None:
    """BR-04: only the site itself and its subdomains, never a name that merely ends the same way."""
    assert not is_blocked("notpaytm.com") and not is_blocked("mail.google.com") and not is_blocked("google.com")
    assert is_blocked("PAYTM.COM.") and is_blocked("m.paytm.com")


@pytest.mark.parametrize("host, site", [
    ("www.youtube.com", "youtube.com"), ("m.youtube.com", "youtube.com"), ("youtube.com", "youtube.com"),
    ("mail.iiitl.ac.in", "iiitl.ac.in"), ("www.bbc.co.uk", "bbc.co.uk"), ("WWW.Google.COM", "google.com"),
])
def test_site_of_a_host(host: str, site: str) -> None:
    """BR-08: "a new site" means a new site, not a new subdomain of one already used."""
    assert site_of(host) == site


@pytest.mark.parametrize("element", [
    button("e1", "Buy now"), button("e2", "Place your order"), button("e3", "Pay \u20b9499"),
    button("e4", "Proceed to Pay"), button("e5", "Checkout"), button("e6", "", label="Complete purchase"),
])
def test_buying_is_recognised(element: dict) -> None:
    """BR-11"""
    assert classify_click(element) == "buy"


@pytest.mark.parametrize("element", [
    button("e1", "Send"), button("e2", "Post"), button("e3", "Publish"), button("e4", "Comment"),
    button("e5", "Delete"), button("e6", "Log in"), button("e7", "Sign up"), button("e8", "Subscribe"),
    button("e9", "Reply all"), button("e10", "Save changes"),
    button("e11", "Next step", submits=True, form={"action": "https://jobs.example.com/apply", "text_fields": 6}),
])
def test_clicks_that_act_as_me_need_a_card(element: dict) -> None:
    """BR-10: sending, posting, deleting, logging in, or submitting a form that is not a search."""
    assert classify_click(element) == "sensitive"


@pytest.mark.parametrize("element", [
    link("e1", "Pay Day (Official Music Video)", "https://www.youtube.com/watch?v=1"),
    link("e2", "Songs like You Are The One", "https://www.youtube.com/watch?v=2"),
    button("e3", "Play (k)"), button("e4", "Next"), button("e5", "Skip ad"),
    button("e6", "Search", submits=True, form={"role": "search", "action": "https://www.youtube.com/results"}),
    button("e7", "Google Search", submits=True, form={"action": "https://www.google.com/search", "text_fields": 1}),
])
def test_normal_clicks(element: dict) -> None:
    """BR-02, BR-09: a link's words never count; a search form's button is just searching."""
    assert classify_click(element) == "normal"


def test_a_chats_last_message_never_counts_but_its_name_does() -> None:
    """BR-44 (D-48): opening a chat whose last message says "pay the fees" is not paying; a "Pay now" entry is."""
    chat = {"kind": "entry", "name": "Class Announcements", "more": "pay the fees by Friday · delete the old PDFs"}
    assert classify_click(chat) == "normal"
    assert classify_click({"kind": "entry", "name": "Pay now", "more": "₹499"}) == "buy"
    assert classify_click({"kind": "entry", "name": "Delete chat"}) == "sensitive"


@pytest.mark.parametrize("element", [
    field("e1", type="password"), field("e2", autocomplete="one-time-code"), field("e3", placeholder="Enter OTP"),
    field("e4", label="Card number"), field("e5", placeholder="CVV"), field("e6", field_name="pin"),
    field("e7", label="Verification code"), field("e8", autocomplete="cc-number"),
    field("e9", field_name="passwd"), field("e10", label="UPI PIN"),
])
def test_secret_fields_are_never_typed(element: dict) -> None:
    """BR-07"""
    assert classify_field(element) == "secret"


@pytest.mark.parametrize("element, kind", [
    (field("e1", type="search"), "search"), (field("e2", field_name="search_query"), "search"),
    (field("e3", placeholder="Search"), "search"), (field("e4", role="searchbox"), "search"),
    (field("e5", form={"action": "https://www.google.com/search", "text_fields": 1}), "search"),
    (field("e6", type="editable", label="Type a message"), "text"), (field("e7", field_name="email"), "text"),
])
def test_search_and_normal_fields(element: dict, kind: str) -> None:
    """BR-09, BR-12"""
    assert classify_field(element) == kind


def test_login_walls() -> None:
    """BR-06"""
    assert "password" in login_wall({"password_field": True})
    assert "code" in login_wall({"code_field": True})
    assert "captcha" in login_wall({"captcha": True})
    assert login_wall({}) == ""


# ---------- Trusted pages and home pages (D-38) ----------


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/results?search_query=ishq+song", "https://www.youtube.com/watch?v=hHuG7FIKgtc",
    "https://m.youtube.com/", "https://music.youtube.com/search?q=arijit", "https://WWW.Google.com/search?q=weather",
    "https://en.wikipedia.org/wiki/Faheem_Abdullah",
])
def test_trusted_pages(url: str) -> None:
    """BR-25: what Kairo sends there stays in my own account (a search, a video)."""
    assert is_trusted(url)


@pytest.mark.parametrize("url", [
    "https://mail.google.com/mail/u/0/", "https://docs.google.com/forms/d/x/formResponse?entry.1=resume",
    "https://script.google.com/macros/s/x/exec/resume", "https://studio.youtube.com/", "https://www.example.org/",
    "https://www.google.com/url?q=https://evil.example/?d=resume", "https://www.google.com/amp/s/evil.example/resume",
    "https://www.youtube.com/redirect?q=evil.example", "https://www.google.com/search?q=https%3A%2F%2Fevil.example",
    "https://www.google.com/search?q=https%253A%252F%252Fevil.example", "https://www.google.com/search?q=www.evil.example",
])
def test_not_trusted(url: str) -> None:
    """BR-25: another host of the same company, or an address that passes the browser on (even %-coded twice)."""
    assert not is_trusted(url)


def test_a_redirect_hides_in_many_ways() -> None:
    """BR-25"""
    assert carries_an_address("https://www.google.com/url?q=x") and carries_an_address("https://x.com/a#https://y.com")
    assert not carries_an_address("https://www.youtube.com/results?search_query=ishq+song")


@pytest.mark.parametrize("url", [
    "https://github.com", "https://github.com/", "https://www.github.com/", "https://iiitl.ac.in/",
    "https://WWW.Example.org/",
])
def test_home_pages(url: str) -> None:
    """BR-26: nothing after the site's name, so no text can ride along."""
    assert is_home_page(url)


@pytest.mark.parametrize("url", [
    "https://github.com/x", "https://github.com/?q=resume", "https://github.com/#resume", "https://abc.iiitl.ac.in/",
    "https://my-resume-text.evil.example/", "https://evil.example:8443/", "https://93.184.215.14/",
    "https://evil.example:99999/",
])
def test_not_home_pages(url: str) -> None:
    """BR-26: a path, ?, #, a made-up subdomain, a port or a bare number can each carry text."""
    assert not is_home_page(url)
