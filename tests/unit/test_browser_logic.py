"""Unit tests for servers/browser_logic.py and the browser cards (D-36 to D-39). Cases BR-01 to BR-13, BR-25 to BR-31.

Chrome is a FakeChrome (tests/fakes.py): pages made of elements, and a record of every command.
YouTube, Google Search and Wikipedia are trusted sites (config.TRUSTED_HOSTS, D-38), so the private-data
cards are tested on sites that are not: example.org and github.com.
"""

import json

import pytest

from agent import approvals, killswitch, taint, web_rules
from agent.approvals import ApprovalError
from agent.web_rules import WebRuleError
from servers import browser_logic
from servers.browser_bridge import BrowserError
from tests.fakes import FakeChrome, button, field, link

RESULTS = "https://www.youtube.com/results?search_query=you+are+the+one"
VIDEO = "https://www.youtube.com/watch?v=abc"
CONTACT = "https://www.example.org/contact"


@pytest.fixture
def chrome(monkeypatch: pytest.MonkeyPatch) -> FakeChrome:
    """My Chrome with YouTube's results page (a search box, the first video, a Subscribe button), the video's
    page, and a contact form on a site that is not trusted."""
    fake = FakeChrome().install(monkeypatch)
    fake.page(RESULTS, "you are the one - YouTube", "You Are The One - Official Video", [
        field("e1", type="text", field_name="search_query", placeholder="Search", on_enter=RESULTS),
        link("e2", "You Are The One (Official Video)", VIDEO),
        button("e3", "Subscribe"),
        button("e4", "Buy now"),
        link("e5", "Shop the merch", "https://shop.example.com/merch"),
    ])
    fake.elements = fake.pages[RESULTS]["elements"]
    fake.elements[1]["goes_to"] = VIDEO
    fake.page(VIDEO, "You Are The One - YouTube", "Now playing", media={"time": 0, "duration": 245})
    fake.page(CONTACT, "Contact us", "Write to us", [field("e1", label="Your message"),
                                                     field("e2", type="search", placeholder="Search this site")])
    return fake


def ask(function, *args, **options):
    """Call a tool the way the server does, for question q1 of conversation chat-A."""
    return function(*args, request="q1", session="chat-A", **options)


# ---------- The everyday case: "play You Are The One on YouTube" ----------


def test_play_a_song_on_youtube_needs_no_card(chrome: FakeChrome) -> None:
    """BR-02, BR-05, BR-19, BR-30 with a fake Chrome: open the results, read them, click the first video, play it."""
    opened = ask(browser_logic.browser_open, RESULTS)
    assert opened["tab"] == 1 and opened["title"] == "you are the one - YouTube" and opened["profile"] == "Personal"
    page = ask(browser_logic.browser_read, 1)
    assert page["elements"] == ['e1 field (search) "Search"', 'e2 link "You Are The One (Official Video)" -> /watch?v=abc',
                                'e3 button "Subscribe"', 'e4 button "Buy now"',
                                'e5 link "Shop the merch" -> https://shop.example.com/merch']
    assert "DATA" in page["note"]
    clicked = ask(browser_logic.browser_click, 1, "e2")
    assert clicked["url"] == VIDEO and clicked["title"] == "You Are The One - YouTube"
    played = browser_logic.browser_media(1, "play")
    assert played == {"action": "play", "tab": 1, "playing": True, "muted": False, "time": 0, "duration": 245,
                      "speed": 1, "fullscreen": False, "picture_in_picture": False, "profile": "Personal"}
    assert approvals.waiting() == []


def test_the_same_song_after_reading_a_file_needs_no_card_either(chrome: FakeChrome) -> None:
    """BR-25 (D-38): the screenshot's problem. After private data, a YouTube search address used to need a card."""
    taint.mark_private("q1", "read a file")
    assert "tab" in ask(browser_logic.browser_open, RESULTS)
    ask(browser_logic.browser_read, 1)
    assert ask(browser_logic.browser_type, 1, "e1", "arijit singh", press_enter=True)["pressed_enter"] is True
    assert ask(browser_logic.browser_click, 1, "e2")["url"] == VIDEO
    assert "tab" in ask(browser_logic.browser_open, "https://www.google.com/search?q=ishq+lyrics")
    assert "tab" in ask(browser_logic.browser_open, "https://en.wikipedia.org/wiki/Faheem_Abdullah")
    assert approvals.waiting() == []


def test_profiles(chrome: FakeChrome, monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-01"""
    assert browser_logic.browser_profiles() == {"profiles": ["Personal"]}
    monkeypatch.setattr(browser_logic.browser_bridge, "profiles", lambda: [])
    assert "No Chrome profile with the Kairo extension" in browser_logic.browser_profiles()["note"]
    with pytest.raises(BrowserError, match="No connected Chrome profile is called"):
        ask(browser_logic.browser_open, RESULTS, profile="College")


# ---------- Refused ----------


def test_blocked_sites_never_reach_chrome(chrome: FakeChrome) -> None:
    """BR-04"""
    with pytest.raises(WebRuleError, match="bank, payment"):
        ask(browser_logic.browser_open, "https://netbanking.hdfcbank.com")
    assert chrome.calls == []


def test_a_redirect_to_a_blocked_site_closes_the_tab(chrome: FakeChrome) -> None:
    """BR-04: the page itself ended up somewhere Kairo never goes."""
    chrome.redirects["https://bit.ly/x"] = "https://paytm.com/login"
    with pytest.raises(WebRuleError, match="Kairo closed the tab"):
        ask(browser_logic.browser_open, "https://bit.ly/x")
    assert chrome.did("close") == [{"tab": 1}] and chrome.tabs == {}


def test_never_buys(chrome: FakeChrome) -> None:
    """BR-11: refused, and no card either."""
    ask(browser_logic.browser_open, RESULTS)
    with pytest.raises(WebRuleError, match="Kairo never buys anything"):
        ask(browser_logic.browser_click, 1, "e4")
    assert approvals.waiting() == [] and chrome.did("click") == []


def test_never_types_a_password_or_code(chrome: FakeChrome) -> None:
    """BR-07"""
    chrome.page("https://www.linkedin.com/login", "LinkedIn Login", "", [field("e1", type="password", label="Password")])
    ask(browser_logic.browser_open, "https://www.linkedin.com/login")
    with pytest.raises(WebRuleError, match="browser_hand_over"):
        ask(browser_logic.browser_type, 1, "e1", "hunter2")
    assert chrome.did("type") == []


# ---------- Cards ----------


def test_a_click_that_acts_as_me_makes_a_card(chrome: FakeChrome) -> None:
    """BR-10, BR-13: Subscribe waits for my card; approving clicks exactly that button."""
    ask(browser_logic.browser_open, RESULTS)
    answer = ask(browser_logic.browser_click, 1, "e3")
    assert answer["needs_approval"] is True and "as you" in answer["why"]
    assert chrome.did("click") == []
    ticket = approvals.get(answer["ticket"])
    assert approvals.describe(ticket).title == "Click “Subscribe” on youtube.com"
    approvals.approve(ticket.id, by="panel")
    assert chrome.did("click") == [{"tab": 1, "ref": "e3", "expect": {"ref": "e3", "kind": "button", "tag": "button",
                                                                       "name": "Subscribe"}, "as_person": False}]


def test_a_card_for_a_page_that_changed_does_nothing(chrome: FakeChrome) -> None:
    """BR-13: the button changed after Kairo asked: approving is refused, nothing is clicked."""
    ask(browser_logic.browser_open, RESULTS)
    ticket = ask(browser_logic.browser_click, 1, "e3")["ticket"]
    chrome.elements[2]["name"] = "Unsubscribe"
    with pytest.raises(ApprovalError, match="changed"):
        approvals.approve(ticket, by="panel")
    assert chrome.did("click") == []


def test_searching_with_nothing_private_happens_at_once(chrome: FakeChrome) -> None:
    """BR-09"""
    ask(browser_logic.browser_open, RESULTS)
    typed = ask(browser_logic.browser_type, 1, "e1", "arijit singh", press_enter=True)
    assert typed["typed_characters"] == 12 and typed["pressed_enter"] is True
    assert chrome.did("type")[0]["text"] == "arijit singh"


def test_enter_outside_a_search_box_makes_a_card(chrome: FakeChrome) -> None:
    """BR-12: Enter in a chat box sends the message."""
    chrome.page("https://web.whatsapp.com/", "WhatsApp", "", [field("e1", type="editable", label="Type a message")])
    ask(browser_logic.browser_open, "https://web.whatsapp.com/")
    answer = ask(browser_logic.browser_type, 1, "e1", "hi", press_enter=True)
    assert answer["needs_approval"] is True and "Enter" in answer["why"] and chrome.did("type") == []


# ---------- The private-data rule (D-37) ----------


def test_after_private_data_a_new_site_needs_a_card(chrome: FakeChrome) -> None:
    """BR-08: once a file was read, a NEW site that is not trusted waits for my card; nothing opens before I approve."""
    taint.mark_private("q1", "read a file")
    answer = ask(browser_logic.browser_open, "https://www.example.org/news")
    assert answer["needs_approval"] is True and chrome.did("open") == []
    ticket = approvals.get(answer["ticket"])
    assert approvals.describe(ticket).title == "Open example.org in Chrome"
    approvals.approve(ticket.id, by="panel")
    assert chrome.did("open") == [{"url": "https://www.example.org/news"}]
    assert "example.org" in taint.sites("q1", None)  # approved once: the chat may come back to it


def test_after_private_data_a_site_already_used_stays_free(chrome: FakeChrome) -> None:
    """BR-08: github.com was used before; an address on it opens at once, but text after ? asks."""
    ask(browser_logic.browser_open, "https://github.com/explore")
    taint.mark_private("q1", "read a file")
    assert "tab" in ask(browser_logic.browser_open, "https://github.com/topics")
    assert ask(browser_logic.browser_open, "https://github.com/search?q=resume")["needs_approval"] is True


def test_after_private_data_typing_needs_a_card_with_the_exact_text(chrome: FakeChrome) -> None:
    """BR-08: the card shows exactly what Kairo would type. Also in a search box of a site that is not trusted."""
    ask(browser_logic.browser_open, CONTACT)
    taint.mark_private("q1", "read a file")
    answer = ask(browser_logic.browser_type, 1, "e1", "my resume text")
    assert answer["needs_approval"] is True and chrome.did("type") == []
    description = approvals.describe(approvals.get(answer["ticket"]))
    assert "my resume text" in description.lines and "private data" in description.footer
    assert ask(browser_logic.browser_type, 1, "e2", "my resume text")["needs_approval"] is True


def test_after_private_data_a_link_to_a_new_site_needs_a_card(chrome: FakeChrome) -> None:
    """BR-08: a link to a trusted site is fine; a link to a new one waits."""
    ask(browser_logic.browser_open, RESULTS)
    taint.mark_private("q1", "read a file")
    assert ask(browser_logic.browser_click, 1, "e5")["needs_approval"] is True
    assert ask(browser_logic.browser_click, 1, "e2")["url"] == VIDEO


def test_reading_a_page_counts_as_private(chrome: FakeChrome) -> None:
    """BR-05, BR-27 (D-37): in my own Chrome I may be logged in anywhere, so a read page counts."""
    ask(browser_logic.browser_open, CONTACT)
    assert not taint.is_private("q1", None)
    ask(browser_logic.browser_read, 1)
    assert taint.is_private("q1", None)


def test_reading_a_trusted_page_does_not_count_as_private(chrome: FakeChrome) -> None:
    """BR-27 (D-38): YouTube's results are not my private data, so the next new site still opens at once."""
    ask(browser_logic.browser_open, RESULTS)
    ask(browser_logic.browser_read, 1)
    assert not taint.is_private("q1", None)
    assert "tab" in ask(browser_logic.browser_open, "https://www.example.org/news")


# ---------- Trusted sites and home pages (D-38) ----------


@pytest.mark.parametrize("url", [
    "https://www.google.com/url?q=https://evil.example/collect?d=my+resume",   # Google sends the browser on
    "https://www.youtube.com/redirect?q=https%3A%2F%2Fevil.example%2F%3Fd%3Dresume",
    "https://mail.google.com/mail/u/0/#inbox",                                 # Gmail is not Google Search
])
def test_after_private_data_a_trusted_looking_address_that_is_not_still_asks(chrome: FakeChrome, url: str) -> None:
    """BR-25: a redirect hidden in a trusted address, or another host of the same company, is not trusted."""
    taint.mark_private("q1", "read a file")
    assert ask(browser_logic.browser_open, url)["needs_approval"] is True
    assert chrome.did("open") == []


def test_any_home_page_opens_at_once_but_is_not_remembered(chrome: FakeChrome) -> None:
    """BR-26: https://github.com/ carries no text, so it opens; but text to github.com later still asks,
    because a site opened for free after private data was never checked by me."""
    taint.mark_private("q1", "read a file")
    assert "tab" in ask(browser_logic.browser_open, "https://github.com/")
    assert "github.com" not in taint.sites("q1", None)
    assert ask(browser_logic.browser_open, "https://github.com/my-resume-text")["needs_approval"] is True


@pytest.mark.parametrize("url", ["https://my-resume-text.example.org/", "https://www.example.org:8443/",
                                 "https://93.184.215.14/"])
def test_after_private_data_a_home_page_that_could_carry_text_asks(chrome: FakeChrome, url: str) -> None:
    """BR-26: a made-up subdomain, a port number or a bare number can carry text, so they are not home pages."""
    taint.mark_private("q1", "read a file")
    assert ask(browser_logic.browser_open, url)["needs_approval"] is True


def test_a_trusted_list_never_unblocks_a_bank(chrome: FakeChrome, monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-25: even if a bank were added to TRUSTED_HOSTS by mistake, it stays refused."""
    monkeypatch.setattr(web_rules, "TRUSTED_HOSTS", web_rules.TRUSTED_HOSTS | {"netbanking.hdfcbank.com"})
    with pytest.raises(WebRuleError, match="bank, payment"):
        ask(browser_logic.browser_open, "https://netbanking.hdfcbank.com/")
    assert chrome.calls == []


def test_subscribe_on_a_trusted_site_still_needs_a_card(chrome: FakeChrome) -> None:
    """BR-10, BR-25: trusted is about where text goes, not about acting as me."""
    ask(browser_logic.browser_open, RESULTS)
    assert ask(browser_logic.browser_click, 1, "e3")["needs_approval"] is True


# ---------- A short read (BR-28) ----------


def youtube_results_page() -> list[dict]:
    """Like YouTube's real results page (228 elements, 67 KB in the 2026-11-30 log): a side menu, ads with
    600-character links, and per video a title link, a menu button and the channel twice."""
    ad = "https://www.googleadservices.com/pagead/aclk?sa=L&ai=" + "C" * 600
    elements = [link(f"e{n}", f"Menu entry {n}", f"https://www.youtube.com/feed/menu{n}") for n in range(1, 80)]
    for video in range(30):
        n = 100 + video * 6
        elements += [
            link(f"e{n}", f"Song number {video} | Faheem Abdullah | Official Lyrical Video {video} 3 minutes",
                 f"https://www.youtube.com/watch?v=video{video:05d}&pp=ygUJaXNocSBzb25n"),
            button(f"e{n + 1}", "Action menu"),
            link(f"e{n + 2}", f"Go to channel Singer {video}", f"https://www.youtube.com/@singer{video}"),
            link(f"e{n + 3}", f"Singer {video}", f"https://www.youtube.com/@singer{video}"),
            link(f"e{n + 4}", "Sponsored: learn more", ad),
            link(f"e{n + 5}", "Ishq special " * 2, f"https://www.youtube.com/watch?v=ishq{video:04d}&si=abc"),
        ]
    return elements


def test_a_big_page_fits_in_one_answer(chrome: FakeChrome) -> None:
    """BR-28: no ads, each link once, short same-site addresses, no tracking parts, and a small answer."""
    big = "https://www.youtube.com/results?search_query=ishq"
    chrome.page(big, "ishq - YouTube", "Ishq\n" * 5000, youtube_results_page())
    ask(browser_logic.browser_open, big)
    page = ask(browser_logic.browser_read, 1)
    lines = page["elements"]
    assert not any("googleadservices" in line or "Sponsored" in line for line in lines)
    assert 'e100 link "Song number 0 | Faheem Abdullah | Official Lyrical Video 0 3 minutes" -> /watch?v=video00000' in lines
    assert sum("/@singer0" in line for line in lines) == 1
    assert not any("pp=" in line or "si=" in line for line in lines)
    assert len(page["text"]) == browser_logic.MAX_TEXT and page["more_text"] is True
    assert len(json.dumps(page, ensure_ascii=False)) < 25_000


def test_find_keeps_only_what_matches(chrome: FakeChrome) -> None:
    """BR-28: find="ishq" brings only the matching elements and text lines."""
    big = "https://www.youtube.com/results?search_query=ishq"
    chrome.page(big, "ishq - YouTube", "Home\nIshq - Faheem Abdullah\nShorts", youtube_results_page())
    ask(browser_logic.browser_open, big)
    page = ask(browser_logic.browser_read, 1, find="ISHQ")
    assert len(page["elements"]) == 30 and all("Ishq special" in line for line in page["elements"])
    assert page["text"] == "Ishq - Faheem Abdullah"


def test_a_page_with_too_many_elements_says_so(chrome: FakeChrome) -> None:
    """BR-28: past the limit the list stops, and the AI is told to use find."""
    many = [button(f"e{n}", f"Button number {n} with a fairly long name") for n in range(1, 1000)]
    chrome.page("https://www.example.org/", "Many", "", many)
    ask(browser_logic.browser_open, "https://www.example.org/")
    page = ask(browser_logic.browser_read, 1)
    assert "find=" in page["more_elements"]
    assert sum(len(line) for line in page["elements"]) <= browser_logic.MAX_ELEMENT_CHARS


def test_a_link_without_words_gives_way_to_the_same_link_with_words(chrome: FakeChrome) -> None:
    """BR-28: a thumbnail (no words) and its title go to the same video: the AI sees the title."""
    chrome.page("https://www.example.org/", "Videos", "", [link("e1", "", "https://www.example.org/v/1"),
                                                           link("e2", "My video", "https://www.example.org/v/1")])
    ask(browser_logic.browser_open, "https://www.example.org/")
    assert ask(browser_logic.browser_read, 1)["elements"] == ['e2 link "My video" -> /v/1']


# ---------- Seeing and controlling it (D-39) ----------


def test_media_controls(chrome: FakeChrome) -> None:
    """BR-30: pause, skip ahead and back, mute; the answer is the video's state."""
    ask(browser_logic.browser_open, VIDEO)
    browser_logic.browser_media(1, "play")
    assert browser_logic.browser_media(1, "forward", seconds=30)["time"] == 30
    assert browser_logic.browser_media(1, "back")["time"] == 20
    assert browser_logic.browser_media(1, "pause")["playing"] is False
    assert browser_logic.browser_media(1, "mute")["muted"] is True


def test_media_dry_run_changes_nothing(chrome: FakeChrome) -> None:
    """BR-30"""
    ask(browser_logic.browser_open, VIDEO)
    answer = browser_logic.browser_media(1, "forward", seconds=30, dry_run=True)
    assert answer["dry_run"] is True and answer["would"] == "skip forward 30 seconds"
    assert chrome.did("media") == []


@pytest.mark.parametrize(("action", "seconds", "message"), [
    ("next", 10, "Unknown action"), ("forward", 0, "seconds must be"), ("forward", 99999, "seconds must be"),
    ("forward", True, "seconds must be"), ("eject", 10, "Unknown action"),
])
def test_media_refuses_unknown_actions_and_odd_seconds(chrome: FakeChrome, action: str, seconds: int,
                                                       message: str) -> None:
    """BR-30"""
    ask(browser_logic.browser_open, VIDEO)
    with pytest.raises(BrowserError, match=message):
        browser_logic.browser_media(1, action, seconds=seconds)


def test_media_errors_reach_the_ai(chrome: FakeChrome) -> None:
    """BR-30, BR-36: a page without a video; and what Chrome lets only a person do, before I allowed it."""
    ask(browser_logic.browser_open, RESULTS)
    with pytest.raises(BrowserError, match="no video or song"):
        browser_logic.browser_media(1, "pause")
    chrome.pages[VIDEO]["media"]["no_person"] = True
    ask(browser_logic.browser_open, VIDEO)
    with pytest.raises(BrowserError, match="Let Kairo act as a person"):
        browser_logic.browser_media(2, "fullscreen")


def test_kairo_shows_the_tab_it_works_in(chrome: FakeChrome) -> None:
    """BR-31: reading or clicking in a tab brings it to the front; browser_show switches; browser_tabs says which."""
    ask(browser_logic.browser_open, RESULTS)
    ask(browser_logic.browser_open, CONTACT)
    assert chrome.shown == 2
    ask(browser_logic.browser_read, 1)
    assert chrome.shown == 1
    assert browser_logic.browser_show(2)["shown"] == 2 and chrome.shown == 2
    assert [tab["active"] for tab in browser_logic.browser_tabs()["tabs"]] == [False, True]


def test_show_dry_run_changes_nothing(chrome: FakeChrome) -> None:
    """BR-31"""
    ask(browser_logic.browser_open, RESULTS)
    ask(browser_logic.browser_open, CONTACT)
    answer = browser_logic.browser_show(1, dry_run=True)
    assert answer["dry_run"] is True and answer["would_show"] == 1 and chrome.shown == 2
    with pytest.raises(BrowserError, match="Kairo"):
        browser_logic.browser_show(42)


# ---------- My turn in Chrome ----------


def test_a_login_wall_hands_over_to_me(chrome: FakeChrome) -> None:
    """BR-06: the read says so; browser_hand_over makes a "your turn" card; approving means "done"."""
    chrome.page("https://www.linkedin.com/login", "LinkedIn Login", "Sign in", [field("e1", type="password")],
                signals={"password_field": True})
    ask(browser_logic.browser_open, "https://www.linkedin.com/login")
    assert "browser_hand_over" in ask(browser_logic.browser_read, 1)["needs_you"]
    answer = browser_logic.browser_hand_over(1, "log in to LinkedIn", request="q1")
    ticket = approvals.get(answer["ticket"])
    assert approvals.describe(ticket).title == "Your turn in Chrome: log in to LinkedIn"
    approvals.approve(ticket.id, by="panel")
    assert "go on" in approvals.status_text(approvals.get(ticket.id))


def test_only_kairos_tabs(chrome: FakeChrome) -> None:
    """BR-14 (fake): a tab Kairo did not open is refused by the extension."""
    with pytest.raises(BrowserError, match="Kairo"):
        ask(browser_logic.browser_read, 42)


def test_nothing_while_stopped(chrome: FakeChrome) -> None:
    """BR-15: no card can be made while the kill switch is on."""
    ask(browser_logic.browser_open, RESULTS)
    killswitch.stop("panel")
    with pytest.raises(ApprovalError, match="stopped"):
        ask(browser_logic.browser_click, 1, "e3")


# ---------- Searching like a person (BR-32) ----------


@pytest.fixture
def youtube_home(chrome: FakeChrome) -> FakeChrome:
    """YouTube's home page: a menu link, and the search box that goes to the results on Enter."""
    chrome.page("https://www.youtube.com/", "YouTube", "Home", [
        link("e1", "Home", "https://www.youtube.com/"),
        field("e2", field_name="search_query", placeholder="Search", on_enter=RESULTS),
    ])
    return chrome


def test_search_types_into_the_search_box_and_presses_enter(youtube_home: FakeChrome) -> None:
    """BR-32: one call: open, find the search box, type, Enter. The answer is the results page."""
    answer = ask(browser_logic.browser_search, "https://www.youtube.com/", "you are the one")
    assert answer["url"] == RESULTS and answer["typed_characters"] == 15 and answer["pressed_enter"] is True
    typed = youtube_home.did("type")
    assert [(call["ref"], call["text"], call["enter"]) for call in typed] == [("e2", "you are the one", True)]
    assert approvals.waiting() == []


def test_search_on_youtube_after_private_data_needs_no_card(youtube_home: FakeChrome) -> None:
    """BR-25, BR-32"""
    taint.mark_private("q1", "read a file")
    assert ask(browser_logic.browser_search, "https://www.youtube.com/", "ishq")["url"] == RESULTS
    assert approvals.waiting() == []


def test_search_on_another_site_after_private_data_shows_the_text_on_a_card(chrome: FakeChrome) -> None:
    """BR-32: the home page opens (D-38), but typed text there could carry my data out: a card."""
    chrome.page("https://www.example.org/", "Example", "", [field("e1", type="search", placeholder="Search")])
    taint.mark_private("q1", "read a file")
    answer = ask(browser_logic.browser_search, "https://www.example.org/", "my resume text")
    assert answer["needs_approval"] is True and chrome.did("type") == []
    assert "my resume text" in approvals.describe(approvals.get(answer["ticket"])).lines


def test_search_with_nothing_private_needs_no_card_anywhere(chrome: FakeChrome) -> None:
    """BR-32: reading the page makes the chat private, but the words were chosen BEFORE Kairo read it."""
    chrome.page("https://www.example.org/", "Example", "", [field("e1", type="search", placeholder="Search")])
    answer = ask(browser_logic.browser_search, "https://www.example.org/", "kairo")
    assert answer["typed_characters"] == 5 and approvals.waiting() == []


def test_search_on_a_page_without_a_search_box(chrome: FakeChrome) -> None:
    """BR-32: the AI is told what to do instead."""
    with pytest.raises(BrowserError, match="no search box"):
        ask(browser_logic.browser_search, CONTACT.replace("contact", "about"), "x")


def test_search_dry_run_changes_nothing(chrome: FakeChrome) -> None:
    """BR-32"""
    answer = ask(browser_logic.browser_search, "https://www.youtube.com/", "ishq", dry_run=True)
    assert answer["dry_run"] is True and "4 characters" in answer["would"] and chrome.calls == []
    with pytest.raises(WebRuleError, match="bank, payment"):
        ask(browser_logic.browser_search, "https://www.paypal.com/", "x", dry_run=True)


# ---------- Switching tabs like a person (BR-33, D-40) ----------


@pytest.fixture
def my_tabs(chrome: FakeChrome) -> FakeChrome:
    """My own Gmail and WhatsApp tabs, then Kairo's YouTube tab, which is showing."""
    chrome.own_tab("https://mail.google.com/mail/u/0/#inbox", "Inbox (3) - me@gmail.com - Gmail")
    chrome.own_tab("https://web.whatsapp.com/", "(5) WhatsApp")
    ask(browser_logic.browser_open, RESULTS)
    return chrome


def test_switch_tabs_by_next_previous_number_and_words(my_tabs: FakeChrome) -> None:
    """BR-33: like Ctrl+Tab, any of my tabs; the AI hears the site and position."""
    previous = browser_logic.browser_switch_tab("previous")
    assert previous == {"tab": 101, "site": "web.whatsapp.com", "position": 2, "of": 3, "kairo_tab": False,
                        "profile": "Personal", "note": browser_logic.OWN_TAB}
    assert my_tabs.shown == 101
    assert browser_logic.browser_switch_tab("next")["tab"] == 1 and my_tabs.shown == 1
    assert browser_logic.browser_switch_tab("1")["site"] == "mail.google.com"
    assert browser_logic.browser_switch_tab("WhatsApp")["position"] == 2
    assert browser_logic.browser_switch_tab("last")["kairo_tab"] is True


def test_switching_never_tells_the_ai_my_tab_names(my_tabs: FakeChrome) -> None:
    """BR-33: the title ("Inbox (3) - me@gmail.com") stays in Kairo's code, to find the window."""
    answer = browser_logic.browser_switch_tab("gmail")
    assert "title" not in answer and "me@gmail.com" not in str(answer) and "Inbox" not in str(answer)


def test_my_own_tab_is_shown_but_never_read(my_tabs: FakeChrome) -> None:
    """BR-33 (D-40): switching shows it; reading or clicking in it is still refused."""
    tab = browser_logic.browser_switch_tab("whatsapp")["tab"]
    with pytest.raises(BrowserError, match="Kairo"):
        ask(browser_logic.browser_read, tab)
    with pytest.raises(BrowserError, match="Kairo"):
        ask(browser_logic.browser_click, tab, "e1")


@pytest.mark.parametrize(("to", "message"), [
    ("netflix", "No open tab has"), ("9", "no tab 9"), ("", "Say which tab"), ("x" * 101, "Say which tab"),
])
def test_switching_to_a_tab_that_is_not_there(my_tabs: FakeChrome, to: str, message: str) -> None:
    """BR-33"""
    with pytest.raises(BrowserError, match=message):
        browser_logic.browser_switch_tab(to)


def test_switch_dry_run_changes_nothing(my_tabs: FakeChrome) -> None:
    """BR-33"""
    answer = browser_logic.browser_switch_tab("gmail", dry_run=True)
    assert answer["dry_run"] is True and answer["would_switch_to"] == 100 and my_tabs.shown == 1



# ---------- What Chrome lets only a person do (BR-36 to BR-38, D-41) ----------


def test_full_screen_picture_in_picture_and_speed(chrome: FakeChrome) -> None:
    """BR-36: the answer says the new state, so the AI can tell the user it worked."""
    ask(browser_logic.browser_open, VIDEO)
    assert browser_logic.browser_media(1, "fullscreen")["fullscreen"] is True
    assert browser_logic.browser_media(1, "exit_fullscreen")["fullscreen"] is False
    assert browser_logic.browser_media(1, "picture_in_picture")["picture_in_picture"] is True
    assert browser_logic.browser_media(1, "speed", speed=1.5)["speed"] == 1.5
    assert browser_logic.browser_media(1, "speed", speed=2, dry_run=True)["would"] == "play at 2x speed"


@pytest.mark.parametrize("speed", [0.1, 4, True, "fast"])
def test_odd_speeds_are_refused(chrome: FakeChrome, speed: object) -> None:
    """BR-36"""
    ask(browser_logic.browser_open, VIDEO)
    with pytest.raises(BrowserError, match="speed must be"):
        browser_logic.browser_media(1, "speed", speed=speed)


def test_a_click_as_a_person_goes_to_chrome_as_one(chrome: FakeChrome) -> None:
    """BR-37: the same element check; the extension clicks through the debugger."""
    ask(browser_logic.browser_open, RESULTS)
    ask(browser_logic.browser_click, 1, "e2", as_person=True)
    assert chrome.did("click")[0]["as_person"] is True


def test_a_click_as_a_person_keeps_every_rule(chrome: FakeChrome) -> None:
    """BR-37: Subscribe still waits for my card (which says it is a real click); Buy is still refused."""
    ask(browser_logic.browser_open, RESULTS)
    answer = ask(browser_logic.browser_click, 1, "e3", as_person=True)
    assert answer["needs_approval"] is True and chrome.did("click") == []
    ticket = approvals.get(answer["ticket"])
    assert "As a person: a real mouse click, through Chrome's debugger" in approvals.describe(ticket).lines
    approvals.approve(ticket.id, by="panel")
    assert chrome.did("click")[0]["as_person"] is True
    with pytest.raises(WebRuleError, match="never buys"):
        ask(browser_logic.browser_click, 1, "e4", as_person=True)


def test_scroll_like_the_mouse_wheel(chrome: FakeChrome) -> None:
    """BR-38: on screen, in front; the AI hears when it reached the bottom."""
    ask(browser_logic.browser_open, RESULTS)
    ask(browser_logic.browser_open, CONTACT)
    answer = browser_logic.browser_scroll(1, "bottom")
    assert answer == {"scrolled": "bottom", "tab": 1, "area": "the page", "moved_pixels": 2200, "at_top": False,
                      "at_bottom": True, "profile": "Personal"}
    assert chrome.scrolled == [(1, "bottom")] and chrome.shown == 1


def test_scroll_the_panel_that_holds_an_element(chrome: FakeChrome) -> None:
    """BR-46 (D-48): in WhatsApp the page never moves; with a chat's ref, its panel (the chat list) scrolls."""
    ask(browser_logic.browser_open, RESULTS)
    answer = browser_logic.browser_scroll(1, "down", ref="e7")
    assert chrome.scrolled == [(1, "down", "e7")] and answer["area"] == "Chat list"


def test_an_entry_shows_its_name_and_its_preview() -> None:
    """BR-44 (D-48): a WhatsApp chat is one line: its name, then its last message."""
    entry = {"ref": "e7", "kind": "entry", "name": "IIIT Lucknow 28", "more": "Pratibha: DP · 14:35"}
    assert browser_logic._line(entry, "") == 'e7 entry "IIIT Lucknow 28" · Pratibha: DP · 14:35'


def test_scroll_refuses_odd_directions_and_dry_run_moves_nothing(chrome: FakeChrome) -> None:
    """BR-38"""
    ask(browser_logic.browser_open, RESULTS)
    with pytest.raises(BrowserError, match="Unknown direction"):
        browser_logic.browser_scroll(1, "sideways")
    assert browser_logic.browser_scroll(1, "down", dry_run=True)["would"] == "scroll down in tab 1"
    assert chrome.scrolled == []



def test_needs_a_person_never_looks_like_the_videos_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-39: today's bug. An older extension passed page.js's answer on, and Kairo read it as "paused, not full
    screen" with no reason. Now it is an error that says why."""
    answer = {"needs_person": True, "why": "Chrome lets only a person turn on full screen.", "profile": "Personal"}
    monkeypatch.setattr(browser_logic.browser_bridge, "send", lambda *arguments, **options: answer)
    with pytest.raises(BrowserError, match="only a person turn on full screen.*did not act as a person"):
        browser_logic.browser_media(1, "fullscreen")
