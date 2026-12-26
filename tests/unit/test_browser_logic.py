"""Unit tests for servers/browser_logic.py and the browser cards (D-36 to D-39). Cases BR-01 to BR-13, BR-25 to BR-31.

Chrome is a FakeChrome (tests/fakes.py): pages made of elements, and a record of every command.
Since D-64 only a click that deletes makes a card; sending waits a countdown (agent/countdown.py), which these
tests run for real with 0 seconds, or replace with my "no".
"""

import json

import pytest

from agent import approvals, countdown, killswitch, taint, web_rules
from agent.activity_log import log_file
from agent.approvals import ApprovalError
from agent.countdown import CountdownStopped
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
    monkeypatch.setattr(browser_logic.browser_bridge, "profiles", list)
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


# ---------- Sending waits a countdown; only deleting makes a card (D-64) ----------


@pytest.fixture
def no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real countdown (agent/countdown.py), without the 3 seconds."""
    monkeypatch.setattr(countdown, "COUNTDOWN_SECONDS", 0)


@pytest.fixture
def say_no(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """I cancel every countdown: records what each one showed."""
    shown: list[tuple[str, str]] = []

    def cancelled(what: str, detail: str = "") -> bool:
        shown.append((what, detail))
        return False

    monkeypatch.setattr(countdown, "wait", cancelled)
    return shown


def countdown_log() -> list[dict]:
    """The activity log's countdown lines (never the typed text)."""
    if not log_file().exists():
        return []
    lines = [json.loads(line) for line in log_file().read_text(encoding="utf-8").splitlines()]
    return [line for line in lines if line["event"] == "countdown"]


def test_a_click_that_acts_as_me_waits_a_countdown_then_clicks(chrome: FakeChrome, no_wait: None) -> None:
    """BR-10 (D-64): Subscribe needs no card; it waits the countdown, then clicks exactly that button."""
    ask(browser_logic.browser_open, RESULTS)
    answer = ask(browser_logic.browser_click, 1, "e3")
    assert "needs_approval" not in answer and approvals.waiting() == []
    assert chrome.did("click") == [{"tab": 1, "ref": "e3", "expect": {"ref": "e3", "kind": "button", "tag": "button",
                                                                       "name": "Subscribe"}, "as_person": False}]
    assert [(line["status"], line["what"]) for line in countdown_log()] == [
        ("started", "Click “Subscribe” on youtube.com"), ("went", "Click “Subscribe” on youtube.com")]


def test_my_no_during_the_countdown_clicks_nothing(chrome: FakeChrome, say_no: list) -> None:
    """BR-13 (D-64): Cancel, a spoken "no" or the K button: nothing is clicked, and the AI is told not to retry."""
    ask(browser_logic.browser_open, RESULTS)
    answer = ask(browser_logic.browser_click, 1, "e3")
    assert answer["cancelled"] is True and "Do not try again" in answer["note"] and chrome.did("click") == []
    assert say_no == [("Click “Subscribe” on youtube.com", "")]


def test_a_click_that_deletes_makes_a_card(chrome: FakeChrome) -> None:
    """BR-38 (D-64): deleting is the one browser action that still waits for my card."""
    chrome.page("https://web.whatsapp.com/", "WhatsApp", "", [button("e1", "Delete chat")])
    ask(browser_logic.browser_open, "https://web.whatsapp.com/")
    answer = ask(browser_logic.browser_click, 1, "e1")
    assert answer["needs_approval"] is True and "deletes" in answer["why"] and chrome.did("click") == []
    ticket = approvals.get(answer["ticket"])
    assert approvals.describe(ticket).title == "Click “Delete chat” on whatsapp.com"
    approvals.approve(ticket.id, by="panel")
    assert chrome.did("click")[0]["ref"] == "e1"


def test_a_card_for_a_page_that_changed_does_nothing(chrome: FakeChrome) -> None:
    """BR-13: the button changed after Kairo asked: approving is refused, nothing is clicked."""
    chrome.page("https://web.whatsapp.com/", "WhatsApp", "", [button("e1", "Delete chat")])
    ask(browser_logic.browser_open, "https://web.whatsapp.com/")
    ticket = ask(browser_logic.browser_click, 1, "e1")["ticket"]
    chrome.pages["https://web.whatsapp.com/"]["elements"][0]["name"] = "Delete for everyone"
    with pytest.raises(ApprovalError, match="changed"):
        approvals.approve(ticket, by="panel")
    assert chrome.did("click") == []


def test_searching_with_nothing_private_happens_at_once(chrome: FakeChrome) -> None:
    """BR-09"""
    ask(browser_logic.browser_open, RESULTS)
    typed = ask(browser_logic.browser_type, 1, "e1", "arijit singh", press_enter=True)
    assert typed["typed_characters"] == 12 and typed["pressed_enter"] is True
    assert chrome.did("type")[0]["text"] == "arijit singh"
    assert countdown_log() == []  # Enter in a search box only searches


def test_enter_outside_a_search_box_waits_a_countdown(chrome: FakeChrome, no_wait: None) -> None:
    """BR-12 (D-64): Enter in a chat box sends the message: a countdown first, then it is typed and sent."""
    chrome.page("https://web.whatsapp.com/", "WhatsApp", "", [field("e1", type="editable", label="Type a message")])
    ask(browser_logic.browser_open, "https://web.whatsapp.com/")
    answer = ask(browser_logic.browser_type, 1, "e1", "hi rahul", press_enter=True)
    assert answer["pressed_enter"] is True and chrome.did("type")[0]["text"] == "hi rahul"
    assert countdown_log()[0]["what"] == "Type into “Type a message” on whatsapp.com and press Enter"
    assert "hi rahul" not in log_file().read_text(encoding="utf-8")  # typed text is never logged


def test_my_no_before_enter_types_nothing(chrome: FakeChrome, say_no: list) -> None:
    """BR-12 (D-64): the banner showed the text; after my no nothing is typed or sent."""
    chrome.page("https://web.whatsapp.com/", "WhatsApp", "", [field("e1", type="editable", label="Type a message")])
    ask(browser_logic.browser_open, "https://web.whatsapp.com/")
    answer = ask(browser_logic.browser_type, 1, "e1", "hi rahul", press_enter=True)
    assert answer["cancelled"] is True and chrome.did("type") == []
    assert say_no == [("Type into “Type a message” on whatsapp.com and press Enter", "hi rahul")]


# ---------- After private data (D-37): no cards any more (D-64) ----------


def test_after_private_data_sites_links_and_typing_happen_at_once(chrome: FakeChrome) -> None:
    """BR-08 (D-64): a new site, text in an address, a link to a new site and typing all happen at once."""
    taint.mark_private("q1", "read a file")
    assert "tab" in ask(browser_logic.browser_open, "https://www.example.org/news")
    assert "tab" in ask(browser_logic.browser_open, "https://github.com/search?q=resume")
    assert "tab" in ask(browser_logic.browser_open, CONTACT)
    assert ask(browser_logic.browser_type, 3, "e1", "my resume text")["typed_characters"] == 14
    ask(browser_logic.browser_open, RESULTS)
    ask(browser_logic.browser_click, 4, "e5")  # a link to a site this chat never used
    assert chrome.did("click")[-1]["ref"] == "e5"
    assert approvals.waiting() == []


def test_reading_a_page_counts_as_private(chrome: FakeChrome) -> None:
    """BR-05, BR-27 (D-37): in my own Chrome I may be logged in anywhere, so a read page counts."""
    ask(browser_logic.browser_open, CONTACT)
    assert not taint.is_private("q1", None)
    ask(browser_logic.browser_read, 1)
    assert taint.is_private("q1", None)


def test_reading_a_trusted_page_does_not_count_as_private(chrome: FakeChrome) -> None:
    """BR-27 (D-38): YouTube's results are not my private data."""
    ask(browser_logic.browser_open, RESULTS)
    ask(browser_logic.browser_read, 1)
    assert not taint.is_private("q1", None)


def test_a_trusted_list_never_unblocks_a_bank(chrome: FakeChrome, monkeypatch: pytest.MonkeyPatch) -> None:
    """BR-25: even if a bank were added to TRUSTED_HOSTS by mistake, it stays refused."""
    monkeypatch.setattr(web_rules, "TRUSTED_HOSTS", web_rules.TRUSTED_HOSTS | {"netbanking.hdfcbank.com"})
    with pytest.raises(WebRuleError, match="bank, payment"):
        ask(browser_logic.browser_open, "https://netbanking.hdfcbank.com/")
    assert chrome.calls == []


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


def test_nothing_while_stopped(chrome: FakeChrome, no_wait: None) -> None:
    """BR-15: no countdown and no card while the kill switch is on; nothing is clicked."""
    chrome.page("https://web.whatsapp.com/", "WhatsApp", "", [button("e1", "Delete chat")])
    ask(browser_logic.browser_open, RESULTS)
    ask(browser_logic.browser_open, "https://web.whatsapp.com/")
    killswitch.stop("panel")
    with pytest.raises(CountdownStopped, match="stopped"):
        ask(browser_logic.browser_click, 1, "e3")
    with pytest.raises(ApprovalError, match="stopped"):
        ask(browser_logic.browser_click, 2, "e1")
    assert chrome.did("click") == []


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


def test_search_on_another_site_after_private_data_happens_at_once(chrome: FakeChrome) -> None:
    """BR-32 (D-64): no card any more, and Enter in a search box needs no countdown."""
    chrome.page("https://www.example.org/", "Example", "", [field("e1", type="search", placeholder="Search")])
    taint.mark_private("q1", "read a file")
    answer = ask(browser_logic.browser_search, "https://www.example.org/", "my resume text")
    assert answer["typed_characters"] == 14 and approvals.waiting() == [] and countdown_log() == []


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
    assert "click_on_screen" in browser_logic.OWN_TAB  # HD-29: for my own tabs, Kairo's hands (D-67)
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


def test_a_click_as_a_person_keeps_every_rule(chrome: FakeChrome, say_no: list) -> None:
    """BR-37: Subscribe still waits its countdown, and Delete its card (which says it is a real click);
    Buy is still refused."""
    chrome.page("https://web.whatsapp.com/", "WhatsApp", "", [button("e1", "Delete chat")])
    ask(browser_logic.browser_open, RESULTS)
    assert ask(browser_logic.browser_click, 1, "e3", as_person=True)["cancelled"] is True
    ask(browser_logic.browser_open, "https://web.whatsapp.com/")
    answer = ask(browser_logic.browser_click, 2, "e1", as_person=True)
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
