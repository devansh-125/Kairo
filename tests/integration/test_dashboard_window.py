"""Smoke tests: build the real desktop app windows (hidden) with a FAKE brain, and check what they show.

Cases D-05, C-01 to C-04, A-01 to A-03, AP-20 to AP-25, WB-11 to WB-12 and WK-13 in TEST_CASES.md. No real Claude
is ever called, and approval tests delete only in a temporary sandbox with a fake Recycle Bin.
"""

import gc
import json
import os
import queue
import threading
import time
import tkinter as tk
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from agent import approvals, countdown, killswitch
from agent.approvals import Ticket
from agent.brain import BrainError, Reply
from interfaces import approval_card, desktop_app
from interfaces.chat_view import HANDOFF_DONE, ChatView, plain_text
from interfaces.dashboard import COLORS
from interfaces.desktop_app import WAKE_STATUS_ENTRY, KairoApp, newest_code_time
from interfaces.voice import SAMPLE_RATE


@pytest.fixture(scope="module")
def tk_engine() -> Iterator[tk.Tk]:
    """Start Tk ONCE for all tests in this file. Starting it reads ~30 Tcl files from disk;
    doing that for every test sometimes failed when antivirus was scanning one of them (see DEVLOG)."""
    engine = tk.Tk()
    engine.withdraw()
    yield engine
    engine.destroy()


@pytest.fixture
def root(tk_engine: tk.Tk) -> Iterator[tk.Toplevel]:
    """A fresh, hidden window for each test.

    Afterwards, Python's garbage collector runs HERE, in the main thread. Otherwise it runs later
    in whatever thread is busy (the trash clean-up, a fake brain): freeing a tkinter image there
    stalls that thread for 1 second per image, because tests never run mainloop (see DEVLOG).
    """
    window = tk.Toplevel(tk_engine)
    window.withdraw()
    yield window
    window.destroy()
    gc.collect()


def wait_until(root: tk.Misc, condition, seconds: float = 3.0) -> None:
    """Let the window run (like mainloop) until the condition is true."""
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        root.update()
        time.sleep(0.02)
    assert condition(), "timed out waiting for the window"


def transcript(chat: ChatView) -> str:
    return chat.transcript.get("1.0", "end")


# ---------- Chat ----------


def test_chat_shows_question_and_answer_and_keeps_the_conversation(root: tk.Toplevel) -> None:
    """C-01 and C-02: the answer appears, and the follow-up continues the same conversation."""
    calls: list[tuple[str, str | None]] = []

    def fake_brain(question: str, session_id: str | None) -> Reply:
        calls.append((question, session_id))
        return Reply(f"**Answer** to {question}", "session-1")

    chat = ChatView(root, fake_brain)
    chat._clear_placeholder()
    chat.entry.insert(0, "find my resume")  # typed, then Send
    chat.send()
    assert chat.busy is True
    assert "Kairo  " in transcript(chat)  # the thinking dots are shown
    wait_until(root, lambda: not chat.busy)
    assert "find my resume" in transcript(chat)
    assert "Answer to find my resume" in transcript(chat)  # markdown ** removed
    assert not chat.transcript.tag_ranges("thinking")  # the dots are gone
    assert chat.entry.get() == ""  # the box was cleared

    chat.submit("how big is it?")
    wait_until(root, lambda: not chat.busy)
    assert calls == [("find my resume", None), ("how big is it?", "session-1")]


def test_chat_shows_errors_and_keeps_working(root: tk.Toplevel) -> None:
    """C-03: a brain failure becomes a message, and the chat can be used again."""
    def broken_brain(question: str, session_id: str | None) -> Reply:
        raise BrainError("usage limit reached")

    chat = ChatView(root, broken_brain)
    chat.submit("hi")
    wait_until(root, lambda: not chat.busy)
    assert "usage limit reached" in transcript(chat)
    assert str(chat.send_button.cget("state")) == "normal"


def test_new_chat_forgets_the_conversation(root: tk.Toplevel) -> None:
    """C-04"""
    chat = ChatView(root, lambda question, session_id: Reply("ok", "session-1"))
    chat.submit("hi")
    wait_until(root, lambda: not chat.busy)
    chat.new_chat()
    assert chat.session_id is None


def test_empty_question_and_placeholder_are_not_sent(root: tk.Toplevel) -> None:
    chat = ChatView(root, lambda question, session_id: pytest.fail("should not be called"))
    chat.send()  # the box only holds the grey placeholder text
    assert chat.submit("   ") is False
    assert chat.busy is False


def test_input_row_can_never_be_squeezed_away(root: tk.Toplevel) -> None:
    """C-05: the bug from the screenshot. The input row and chips are packed at the bottom FIRST,
    so the message area (which takes all free space) is packed last and cannot push them out."""
    chat = ChatView(root, lambda question, session_id: Reply("ok", "s"))
    packed = chat.pack_slaves()
    assert packed.index(chat.input_row) < packed.index(chat.transcript)
    assert packed.index(chat.chips) < packed.index(chat.transcript)
    assert chat.input_row.pack_info()["side"] == "bottom"


def test_suggestion_chip_asks_the_question(root: tk.Toplevel) -> None:
    """C-06: clicking a suggestion sends it."""
    asked: list[str] = []
    chat = ChatView(root, lambda question, session_id: asked.append(question) or Reply("ok", "s"))
    first_chip = chat.chips.winfo_children()[0]
    first_chip.invoke()  # same as clicking it
    wait_until(root, lambda: not chat.busy)
    assert asked == [first_chip.cget("text")]


def test_plain_text_removes_markdown() -> None:
    assert plain_text("## Title\n**bold** and `code`") == "Title\nbold and code"


# ---------- The whole app ----------


def test_app_shows_live_events_and_button_turns_busy(root: tk.Toplevel, temporary_activity_log: Path) -> None:
    """D-05 and A-01: activity rows (newest on top, refusals red), status, and the button ring."""
    now = datetime.now().isoformat(timespec="seconds")
    lines = [
        {"time": now, "event": "question", "text": "find my resume"},
        {"time": now, "event": "tool", "tool": "search_files", "status": "refused",
         "args": {"folder": r"C:\Windows"}, "summary": "Refused: Windows system folder"},
    ]
    temporary_activity_log.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")

    app = KairoApp(root, ask_function=lambda question, session_id: Reply("ok", "s"))
    app.launcher.window.withdraw()
    table = app.activity.table
    rows = [table.item(row) for row in table.get_children()]
    assert rows[0]["values"][1] == "search_files" and rows[0]["tags"] == ["refused"]
    assert rows[1]["values"][1] == "You asked"
    assert 'Working on: "find my resume"' in app.status.cget("text")
    assert "1 refused" in app.activity.counts.cget("text")
    assert app.launcher.canvas.itemcget(app.launcher.ring, "outline") == COLORS["busy"]  # green = busy
    assert app.badge.cget("text") == "●  Working"


def test_button_opens_and_hides_the_panel(root: tk.Toplevel) -> None:
    """A-02: the panel starts hidden; a click opens it; closing it only hides it."""
    app = KairoApp(root, ask_function=lambda question, session_id: Reply("ok", "s"))
    app.launcher.window.withdraw()
    assert root.state() == "withdrawn"
    app.toggle_panel()
    assert root.state() == "normal"
    app.toggle_panel()
    assert root.state() == "withdrawn"


class FakeUtterance:
    """Sentences handed to the voice while Claude writes them (D-69), and whether the block was closed."""

    def __init__(self) -> None:
        self.sentences: list[str] = []
        self.ended = False

    def add(self, text: str) -> None:
        self.sentences.append(text)

    def end(self) -> None:
        self.ended = True


class FakeVoice:
    """A pretend microphone and speaker. `heard` is what the 'user' says, one item per listen.

    When `heard` is used up, the 'user' stays quiet (listening never ends), like a real call.
    In a call the 'user' waits for Kairo's answer before saying the next item, unless `talks_while_working`
    (then the next item comes while Kairo still works, D-63).
    """

    def __init__(self, heard: list[str] | None = None, error: str = "", talks_while_working: bool = False) -> None:
        self.talks_while_working = talks_while_working
        self.waiting_for_answer = False
        self.listening_now = False
        self.events: queue.Queue[tuple[str, str]] = queue.Queue()
        self.heard = list(heard or [])
        self.error = error
        self.spoken: list[str] = []   # answers spoken in a call
        self.said: list[str] = []     # short things like "One moment."
        self.fillers = 0              # ...how many of them were fillers (they may be cut short)
        self.listens = 0
        self.stops = 0
        self.interrupts = 0
        self.mic_offs = 0
        self.mic_kept_open: list[bool] = []  # for each listen: did the mic stay open afterwards?
        self.hears = 0                # sentences handed over by "Wake up Kairo" (D-45)
        self.streamed: list[FakeUtterance] = []  # words said while Claude wrote them (D-69)
        self.already_said: list[str] = []        # answers that came after their words were streamed
        self.level = 0.12

    def prepare(self) -> None:
        self.events.put(("status", "ready"))

    def listen(self, keep_mic_open: bool = False) -> None:
        self.listens += 1
        self.mic_kept_open.append(keep_mic_open)
        self.events.put(("status", "listening"))
        if self.error:
            self.events.put(("error", self.error))
        elif keep_mic_open and self.waiting_for_answer and not self.talks_while_working:
            self.listening_now = True  # the 'user' waits for the answer, then speaks
        else:
            self._speak_next(keep_mic_open)

    def _speak_next(self, in_call: bool) -> None:
        if self.heard:
            self.waiting_for_answer = in_call
            self.events.put(("heard", self.heard.pop(0)))

    def answer(self, text: str) -> None:
        """A call's answer, said while the call is already listening (D-63)."""
        self.spoken.append(text)
        self.events.put(("status", "speaking"))
        self.waiting_for_answer = False
        if self.listening_now:
            self.listening_now = False
            self._speak_next(True)

    def hear(self, audio: object, keep: Callable[[str], str] = lambda text: text) -> None:
        """The sentence "Wake up Kairo" heard: the 'user' said the next item of `heard`."""
        self.hears += 1
        self.events.put(("status", "transcribing"))
        text = keep(self.heard.pop(0)) if self.heard else ""
        self.events.put(("heard", text) if text else ("nothing", ""))

    def speak_then_listen(self, text: str) -> None:
        self.spoken.append(text)
        self.events.put(("status", "speaking"))
        self.listen(keep_mic_open=True)

    def say(self, text: str, filler: bool = False) -> None:
        self.said.append(text)
        self.fillers += filler

    def say_stream(self) -> "FakeUtterance":
        self.streamed.append(FakeUtterance())
        return self.streamed[-1]

    def answered(self, text: str) -> None:
        """The answer's words were already said while Claude wrote them: the 'user' may speak again."""
        self.already_said.append(text)
        self.waiting_for_answer = False
        if self.listening_now:
            self.listening_now = False
            self._speak_next(True)

    def interrupt(self) -> None:
        self.interrupts += 1

    def stop_listening(self) -> None:
        self.mic_offs += 1

    def stop(self) -> None:
        self.stops += 1


def test_mode_switch_highlights_the_chosen_mode(root: tk.Toplevel) -> None:
    """A-07: Chat starts active; choosing Voice highlights it and switches the chat to voice mode."""
    fake = FakeVoice()
    app = KairoApp(root, ask_function=lambda question, session_id: Reply("ok", "s"), voice_factory=lambda: fake)
    app.launcher.window.withdraw()
    assert app.mode_buttons["Chat"].cget("bg") == COLORS["accent"]
    app.choose_mode("Voice")
    assert app.mode_buttons["Voice"].cget("bg") == COLORS["accent"]
    assert app.mode_buttons["Chat"].cget("bg") == COLORS["raised"]
    assert app.chat.mode == "voice"


def test_voice_mode_turns_speech_into_a_question(root: tk.Toplevel) -> None:
    """V-15: click the mic, speak; the words are asked; the answer stays as text (not spoken)."""
    asked: list[str] = []
    fake = FakeVoice(heard=["find my resume"])
    chat = ChatView(root, lambda question, session_id: asked.append(question) or Reply("It is in Downloads.", "s"),
                    voice_factory=lambda: fake)
    chat.set_mode("voice")
    chat.mic_clicked()
    wait_until(root, lambda: asked and not chat.busy)
    assert asked == ["find my resume"]
    assert "It is in Downloads." in transcript(chat)
    assert fake.spoken == []
    assert fake.mic_kept_open == [False]  # Voice mode: the mic goes off after the question


def test_call_answers_out_loud_and_listens_again_until_bye(root: tk.Toplevel) -> None:
    """V-16: listen → ask (spoken style) → speak while listening → 'bye' hangs up with a goodbye."""
    asked: list[tuple[str, bool]] = []

    def fake_brain(question: str, session_id: str | None, spoken: bool = False) -> Reply:
        asked.append((question, spoken))
        return Reply("You have about 4,100.", "s")

    fake = FakeVoice(heard=["how many screenshots", "bye"])
    events: list[tuple[str, str]] = []
    chat = ChatView(root, fake_brain, voice_factory=lambda: fake)
    chat.on_call_event = lambda kind, text: events.append((kind, text))
    chat.set_mode("call")  # starts listening right away
    wait_until(root, lambda: "Call ended" in transcript(chat))
    assert asked == [("how many screenshots", True)]  # "bye" was never sent to the brain
    assert fake.spoken == ["You have about 4,100."]
    assert fake.said[-1] == "Okay, bye!"
    assert chat.mode == "chat"
    assert ("you", "how many screenshots") in events and ("kairo", "You have about 4,100.") in events
    assert events[-1] == ("ended", "")
    assert all(fake.mic_kept_open)  # a call keeps the mic on until hang-up (D-21)


def test_call_keeps_listening_through_silence(root: tk.Toplevel) -> None:
    """K-01: unlike Voice mode, a call does not stop when you are quiet."""
    fake = FakeVoice()
    fake.listen = lambda keep_mic_open=False: (setattr(fake, "listens", fake.listens + 1),
                                               fake.events.put(("nothing", "")))
    chat = ChatView(root, lambda question, session_id, spoken=False: Reply("ok", "s"), voice_factory=lambda: fake)
    chat.set_mode("call")
    wait_until(root, lambda: fake.listens >= 3)
    assert chat.mode == "call"


def test_slow_answer_gets_a_filler(root: tk.Toplevel, monkeypatch: pytest.MonkeyPatch) -> None:
    """K-02: if the answer takes a while, Kairo says "One moment" like a person would."""
    import interfaces.chat_view as chat_view_module

    monkeypatch.setattr(chat_view_module, "FILLER_AFTER_MS", 50)

    def slow_brain(question: str, session_id: str | None, spoken: bool = False) -> Reply:
        time.sleep(0.5)
        return Reply("Found it.", "s")

    fake = FakeVoice(heard=["find my resume"])
    chat = ChatView(root, slow_brain, voice_factory=lambda: fake)
    chat.set_mode("call")
    wait_until(root, lambda: fake.spoken == ["Found it."])
    assert fake.said and fake.said[0] in chat_view_module.FILLERS
    assert fake.fillers == 1  # marked as a filler, so the answer may cut it short (WB-13)


class FakeLiveBrain:
    """A pretend warm brain for a call (D-43). A "battery" question first says "Let me check your
    battery." (like Claude before a tool), then the tool takes 0.6 s."""

    def __init__(self, session_id: str | None) -> None:
        self.session_id = session_id
        self.started = threading.Event()
        self.asked: list[str] = []
        self.closed = False

    def start(self) -> None:
        self.started.set()

    def ask(self, question: str, on_progress: Callable[[str], None] | None = None,
            on_speech: Callable[[str | None], None] | None = None) -> Reply:
        self.asked.append(question)
        if on_speech and "stream" in question:  # sentences while Claude writes (D-69): "On it.", a tool, the answer
            return self._stream(question, on_speech, on_progress)
        if "battery" in question and on_progress:
            on_progress("Let me check your **battery**.")
            time.sleep(0.6)
        if "send" in question and on_progress:  # Claude writes between tools, though told not to (D-64)
            on_progress("On it.")
            on_progress("Now I open WhatsApp.")
            on_progress("Now I type the message.")
            time.sleep(0.3)
            return Reply("Sent to Rahul.", "call-session")
        return Reply("It is full.", "call-session")

    def _stream(self, question: str, on_speech: Callable[[str | None], None],
                on_progress: Callable[[str], None] | None) -> Reply:
        if "long" in question:  # 15 sentences of 49 letters: more than MAX_SPOKEN_CHARACTERS (600)
            sentences = [f"Sentence {number:02d} of a very long answer is right here." for number in range(15)]
            for sentence in sentences:
                on_speech(sentence)
            on_speech(None)
            return Reply(" ".join(sentences), "call-session", spoken=True)
        on_speech("On it.")
        on_speech(None)
        if on_progress:
            on_progress("On it.")
        time.sleep(0.4 if "slow" in question else 0.1)  # the tool runs
        on_speech("Your battery is full.")
        time.sleep(0.6 if "slow" in question else 0.0)
        on_speech("It is charging.")
        on_speech(None)
        return Reply("Your battery is full. It is charging.", "call-session", spoken=True)

    def close(self) -> None:
        self.closed = True


def test_a_call_keeps_one_warm_brain(root: tk.Toplevel) -> None:
    """WB-11: the call starts its brain at once and in the same conversation, every question uses it,
    "new chat" starts a fresh one, and hanging up closes it. Typed chat's brain is not used in the call."""
    brains: list[FakeLiveBrain] = []
    cold: list[str] = []
    fake = FakeVoice(heard=["hello", "and now?"])
    chat = ChatView(root, lambda question, session_id, spoken=False: cold.append(question) or Reply("cold", "s"),
                    voice_factory=lambda: fake,
                    call_brain=lambda session_id: brains.append(FakeLiveBrain(session_id)) or brains[-1])
    chat.session_id = "typed-chat"
    chat.set_mode("call")
    assert [brain.session_id for brain in brains] == ["typed-chat"]
    wait_until(root, lambda: brains[0].started.is_set())
    wait_until(root, lambda: len(fake.spoken) == 2 and not chat.busy)
    assert brains[0].asked == ["hello", "and now?"] and cold == []
    assert chat.session_id == "call-session"
    chat.new_chat()
    assert brains[0].closed and [brain.session_id for brain in brains] == ["typed-chat", None]
    chat.end_call()
    assert brains[1].closed and chat.live is None


def test_kairo_says_what_it_is_doing_before_the_answer(root: tk.Toplevel, monkeypatch: pytest.MonkeyPatch) -> None:
    """WB-12: "Let me check your battery." is said and shown while the tool runs, before the answer,
    and no "One moment" filler comes after it."""
    import interfaces.chat_view as chat_view_module

    monkeypatch.setattr(chat_view_module, "FILLER_AFTER_MS", 300)
    fake = FakeVoice(heard=["what's my battery?"])
    events: list[tuple[str, str]] = []
    chat = ChatView(root, lambda question, session_id, spoken=False: Reply("cold", "s"), voice_factory=lambda: fake,
                    call_brain=FakeLiveBrain)
    chat.on_call_event = lambda kind, text: events.append((kind, text))
    chat.set_mode("call")
    wait_until(root, lambda: fake.spoken == ["It is full."])
    assert fake.said == ["Let me check your battery."] and fake.fillers == 0  # markdown gone, no filler
    assert [text for kind, text in events if kind == "kairo"] == ["Let me check your battery.", "It is full."]
    shown = transcript(chat)
    assert shown.index("Let me check your battery.") < shown.index("It is full.")


def test_like_skydive_only_the_first_words_of_a_task_are_said(root: tk.Toplevel) -> None:
    """WB-14 (D-64): "On it." is said; later steps are only shown in the chat; then the one-sentence result."""
    fake = FakeVoice(heard=["send hi to rahul"])
    chat = ChatView(root, lambda question, session_id, spoken=False: Reply("cold", "s"), voice_factory=lambda: fake,
                    call_brain=FakeLiveBrain)
    chat.set_mode("call")
    wait_until(root, lambda: fake.spoken == ["Sent to Rahul."])
    assert fake.said == ["On it."]
    assert "Now I type the message." in transcript(chat)
    chat.end_call()


def test_a_call_says_sentences_while_claude_writes(root: tk.Toplevel, monkeypatch: pytest.MonkeyPatch) -> None:
    """SV-10 (D-69): one utterance per block; "On it." not said again by the progress; no filler; the captions
    grow; the answer is not said a second time when it is complete."""
    import interfaces.chat_view as chat_view_module

    monkeypatch.setattr(chat_view_module, "FILLER_AFTER_MS", 300)  # comes after "On it.", while the tool runs
    fake = FakeVoice(heard=["stream my battery slowly"])
    events: list[tuple[str, str]] = []
    chat = ChatView(root, lambda question, session_id, spoken=False: Reply("cold", "s"), voice_factory=lambda: fake,
                    call_brain=FakeLiveBrain)
    chat.on_call_event = lambda kind, text: events.append((kind, text))
    chat.set_mode("call")
    wait_until(root, lambda: fake.already_said == ["Your battery is full. It is charging."])
    assert [one.sentences for one in fake.streamed] == [["On it."], ["Your battery is full.", "It is charging."]]
    assert all(one.ended for one in fake.streamed)
    assert fake.said == [] and fake.fillers == 0 and fake.spoken == []
    captions = [text for kind, text in events if kind == "kairo"]
    assert captions.index("Your battery is full.") < captions.index("Your battery is full. It is charging.")
    assert "Your battery is full. It is charging." in transcript(chat)
    chat.end_call()


def test_a_very_long_streamed_answer_stops_at_the_limit(root: tk.Toplevel) -> None:
    """SV-11: like a typed answer, speech ends with "The rest is on your screen." after about 600 letters."""
    fake = FakeVoice(heard=["stream a long answer"])
    chat = ChatView(root, lambda question, session_id, spoken=False: Reply("cold", "s"), voice_factory=lambda: fake,
                    call_brain=FakeLiveBrain)
    chat.set_mode("call")
    wait_until(root, lambda: len(fake.already_said) == 1)
    [utterance] = fake.streamed
    assert utterance.sentences[-1] == "The rest is on your screen."
    assert 0 < sum(len(one) for one in utterance.sentences[:-1]) <= 600 and len(utterance.sentences) == 13
    assert "Sentence 14" in transcript(chat)  # the whole answer is still on the screen
    chat.end_call()


def test_hanging_up_mid_stream_says_nothing_more(root: tk.Toplevel) -> None:
    """SV-13: the call ends after the first sentence: the utterance is closed, the rest is never said."""
    fake = FakeVoice(heard=["stream my battery slowly"])
    chat = ChatView(root, lambda question, session_id, spoken=False: Reply("cold", "s"), voice_factory=lambda: fake,
                    call_brain=FakeLiveBrain)
    chat.set_mode("call")
    wait_until(root, lambda: len(fake.streamed) == 2 and fake.streamed[1].sentences == ["Your battery is full."])
    chat.end_call()
    wait_until(root, lambda: not chat.busy)
    assert fake.streamed[1].ended and fake.streamed[1].sentences == ["Your battery is full."]
    assert fake.already_said == [] and fake.spoken == []


def test_mute_and_interrupt(root: tk.Toplevel) -> None:
    """K-03: Mute turns the mic off (Kairo can still talk); tapping the orb stops Kairo talking."""
    fake = FakeVoice()
    chat = ChatView(root, lambda question, session_id, spoken=False: Reply("ok", "s"), voice_factory=lambda: fake)
    chat.set_mode("call")
    assert chat.toggle_mute() is True and fake.mic_offs == 1
    chat.interrupt()
    assert fake.interrupts == 1


def test_voice_errors_are_shown_clearly(root: tk.Toplevel) -> None:
    """V-17: e.g. no microphone or no model: a clear message, and typing still works."""
    fake = FakeVoice(error="I could not use the microphone.")
    chat = ChatView(root, lambda question, session_id: Reply("ok", "s"), voice_factory=lambda: fake)
    chat.mic_clicked()
    wait_until(root, lambda: "could not use the microphone" in transcript(chat))
    assert chat.voice_busy is False
    assert chat.submit("typed question") is True


def test_clicking_the_mic_again_stops_listening(root: tk.Toplevel) -> None:
    """V-18"""
    fake = FakeVoice()
    chat = ChatView(root, lambda question, session_id: Reply("ok", "s"), voice_factory=lambda: fake)
    chat._ensure_voice()
    chat.voice_busy = True  # as if it were listening right now
    chat.mic_clicked()
    assert fake.stops == 1 and chat.voice_busy is False


def test_call_screen_opens_shows_captions_and_hangs_up(root: tk.Toplevel) -> None:
    """K-04: Call swaps the chat for the orb screen; End brings the chat back and highlights Chat."""
    fake = FakeVoice()
    app = KairoApp(root, ask_function=lambda question, session_id, spoken=False: Reply("ok", "s"),
                   voice_factory=lambda: fake)
    app.launcher.window.withdraw()
    app.choose_mode("Call")
    assert app.call_view.winfo_manager() == "pack" and app.tabs.winfo_manager() == ""
    assert app.mode_buttons["Call"].cget("bg") == COLORS["accent"]

    app.call_view.handle("you", "how many screenshots")
    app.call_view.handle("state", "speaking")
    app.call_view.handle("kairo", "About 4,100.")
    assert "how many screenshots" in app.call_view.you_caption.cget("text")
    assert app.call_view.kairo_caption.cget("text") == "About 4,100."
    assert app.call_view.state_label.cget("text") == "Speaking"

    app.call_view.mute_clicked()
    assert app.call_view.mute_button.caption.cget("text") == "Unmute"

    app.call_view.end_clicked()
    assert app.call_view.winfo_manager() == "" and app.tabs.winfo_manager() == "pack"
    assert app.mode_buttons["Chat"].cget("bg") == COLORS["accent"]
    assert app.chat.mode == "chat"


def test_orb_draws_in_every_state(root: tk.Toplevel) -> None:
    """K-05: every state draws without errors (listening grows with the mic level)."""
    fake = FakeVoice()
    app = KairoApp(root, ask_function=lambda question, session_id, spoken=False: Reply("ok", "s"),
                   voice_factory=lambda: fake)
    app.launcher.window.withdraw()
    for state in ["connecting", "listening", "transcribing", "thinking", "speaking", "muted", "error"]:
        app.call_view.state = state
        app.call_view._draw(time.monotonic(), size=(400, 400))
        assert app.call_view.orb.find_all(), state


def test_button_sits_on_the_right_edge(root: tk.Toplevel) -> None:
    """A-03: the button is always at the right edge of the screen."""
    app = KairoApp(root, ask_function=lambda question, session_id: Reply("ok", "s"))
    app.launcher.window.update()
    assert app.launcher.x > root.winfo_screenwidth() // 2
    app.launcher.window.withdraw()


def test_panel_empties_old_kairo_trash_when_it_starts(root: tk.Toplevel, temporary_data_dir: Path) -> None:
    """T-08 (D-24): the always-running panel removes what has been in Kairo's own trash over 24 hours."""
    old = temporary_data_dir / "Trash" / f"{datetime.now() - timedelta(hours=30):%Y%m%d-%H%M%S}-abc123"
    new = temporary_data_dir / "Trash" / f"{datetime.now():%Y%m%d-%H%M%S}-def456"
    for folder in (old, new):
        folder.mkdir(parents=True)
        (folder / "notes.txt").write_text("deleted earlier")
    app = KairoApp(root, ask_function=lambda question, session_id: Reply("ok", "s"))
    app.launcher.window.withdraw()
    wait_until(root, lambda: not old.exists(), seconds=5)
    assert new.exists()


# ---------- Approval cards (D-25) ----------


@pytest.fixture
def quick_arming(monkeypatch: pytest.MonkeyPatch) -> None:
    """Approve arms after 0.05 s instead of 1 s, so the tests stay fast."""
    monkeypatch.setattr(approval_card, "ARM_DELAY_MS", 50)


def chat_with_a_card(root: tk.Misc) -> tuple[ChatView, Ticket]:
    """A chat whose (fake) brain answered "delete my notes" with a ticket, like the real one does."""
    ticket = approvals.create("delete", {"paths": ["Docs/notes.txt"]})
    chat = ChatView(root, lambda question, session_id: Reply("I'll delete notes.txt once you approve.", "s", [ticket]))
    chat.submit("delete my notes")
    wait_until(root, lambda: ticket.id in chat.cards)
    return chat, ticket


def test_card_shows_the_plan_and_approve_runs_it(root: tk.Toplevel, write_sandbox: Path, fake_windows: dict,
                                                 quick_arming: None) -> None:
    """AP-20 and AP-21: the card's plan comes from the ticket; Approve only works after the arming delay."""
    chat, ticket = chat_with_a_card(root)
    card = chat.cards[ticket.id]
    plan = card.plan_text.get("1.0", "end")
    assert str(write_sandbox / "Docs" / "notes.txt") in plan and "Windows Recycle Bin" in plan
    card.approve_button.invoke()  # too early: the button is not armed yet
    card.approve_clicked()        # ...and the click itself checks it too
    assert approvals.get(ticket.id).status == "waiting" and (write_sandbox / "Docs" / "notes.txt").exists()
    wait_until(root, lambda: card.armed)
    card.approve_button.invoke()
    wait_until(root, lambda: "Recycle Bin" in card.outcome.cget("text"))
    assert "notes.txt went to the Recycle Bin" in card.outcome.cget("text")
    assert not (write_sandbox / "Docs" / "notes.txt").exists()
    assert approvals.get(ticket.id).decided_by == "panel"


def test_dont_changes_nothing(root: tk.Toplevel, write_sandbox: Path, fake_windows: dict) -> None:
    """AP-22"""
    chat, ticket = chat_with_a_card(root)
    card = chat.cards[ticket.id]
    card.deny_button.invoke()
    assert "nothing was changed" in card.outcome.cget("text")
    assert (write_sandbox / "Docs" / "notes.txt").exists()
    assert approvals.get(ticket.id).status == "denied"


def test_enter_can_never_approve(root: tk.Toplevel, write_sandbox: Path, fake_windows: dict) -> None:
    """AP-23: the card's buttons never take keyboard focus, so Enter in the chat cannot press them."""
    chat, ticket = chat_with_a_card(root)
    card = chat.cards[ticket.id]
    assert str(card.approve_button.cget("takefocus")) == "0" and str(card.deny_button.cget("takefocus")) == "0"


def call_with_a_card(root: tk.Misc) -> tuple[KairoApp, Ticket]:
    app = KairoApp(root, ask_function=lambda question, session_id, spoken=False: Reply("ok", "s"),
                   voice_factory=lambda: FakeVoice())
    app.launcher.window.withdraw()
    app.choose_mode("Call")
    ticket = approvals.create("delete", {"paths": ["Docs/notes.txt"]})
    app.chat.show_approval(ticket)
    return app, ticket


def test_in_a_call_the_card_is_on_the_call_screen_then_back_in_the_chat(
        root: tk.Toplevel, write_sandbox: Path, fake_windows: dict) -> None:
    """AP-24: during a call the card shows under the orb; hanging up brings an undecided card to the chat."""
    app, ticket = call_with_a_card(root)
    assert len(app.call_view.approval_area.winfo_children()) == 1 and ticket.id not in app.chat.cards
    app.call_view.end_clicked()  # hang up without deciding
    assert app.call_view.approval_area.winfo_children() == []
    assert ticket.id in app.chat.cards and approvals.get(ticket.id).status == "waiting"


def test_deciding_on_the_call_screen_leaves_the_outcome_in_the_chat(
        root: tk.Toplevel, write_sandbox: Path, fake_windows: dict) -> None:
    """AP-25: the outcome becomes Kairo's caption, and a line in the chat for later."""
    app, ticket = call_with_a_card(root)
    [card] = app.call_view.approval_area.winfo_children()
    card.deny_button.invoke()
    assert "nothing was changed" in app.call_view.kairo_caption.cget("text")
    assert "nothing was changed" in transcript(app.chat)
    app.call_view.end_clicked()
    assert ticket.id not in app.chat.cards  # already decided: nothing comes back


def test_after_my_turn_in_chrome_kairo_goes_on_by_itself(root: tk.Toplevel, quick_arming: None) -> None:
    """BR-06 (D-37): I log in myself, click Approve (done), and the chat tells Kairo to continue."""
    ticket = approvals.create("browser_handoff", {"profile": "Personal", "tab": 1, "url": "https://www.linkedin.com/login",
                                                  "task": "log in to LinkedIn"})
    asked: list[str] = []

    def brain(question: str, session_id: str | None) -> Reply:
        asked.append(question)
        return Reply("Please log in to LinkedIn in Chrome." if len(asked) == 1 else "Thanks, going on.", "s",
                     [ticket] if len(asked) == 1 else [])

    chat = ChatView(root, brain)
    chat.submit("apply to the job on LinkedIn")
    wait_until(root, lambda: ticket.id in chat.cards)
    card = chat.cards[ticket.id]
    assert approvals.describe(card.ticket).title == "Your turn in Chrome: log in to LinkedIn"
    wait_until(root, lambda: card.armed)
    card.approve_button.invoke()
    wait_until(root, lambda: len(asked) == 2 and not chat.busy)
    assert asked[1] == HANDOFF_DONE


def card_from_a_newer_kairo() -> Ticket:
    """A waiting ticket of a kind this window does not know. The real bug (DEVLOG 2026-11-28): a panel
    started before moves existed got a "move" card from a new server, and could not build it."""
    ticket = approvals.create("delete", {"paths": ["Docs/notes.txt"]})
    database = approvals._connect()
    with database:
        database.execute("UPDATE tickets SET action = 'teleport' WHERE id = ?", (ticket.id,))
    database.close()
    return approvals.get(ticket.id)


def test_a_card_that_cannot_be_shown_never_freezes_the_chat(root: tk.Toplevel, write_sandbox: Path,
                                                            fake_windows: dict) -> None:
    """AP-26: the other card still shows, a clear line explains, and the chat is not stuck on "Wait..."."""
    good, unknown = approvals.create("delete", {"paths": ["Docs/notes.txt"]}), card_from_a_newer_kairo()
    chat = ChatView(root, lambda question, session_id: Reply("Two cards for you.", "s", [unknown, good]))
    chat.submit("tidy my downloads")
    wait_until(root, lambda: not chat.busy)
    assert good.id in chat.cards and unknown.id not in chat.cards
    assert f"Approval {unknown.id} could not be shown here" in transcript(chat)
    assert chat.send_button.cget("text") == "Send  ➤"
    assert chat.submit("have you done it") is True


def test_any_error_while_showing_an_answer_never_leaves_the_chat_on_wait(
        root: tk.Toplevel, monkeypatch: pytest.MonkeyPatch) -> None:
    """AP-26: the last line of defence: whatever fails while an answer is shown, typing works again."""
    import interfaces.chat_view as chat_view_module

    def broken(text: str) -> str:
        raise ValueError("a bug while showing the answer")

    monkeypatch.setattr(chat_view_module, "plain_text", broken)
    monkeypatch.setattr(root._root(), "report_callback_exception", lambda *error: None)  # expected: keep quiet
    chat = ChatView(root, lambda question, session_id: Reply("hello", "s"))
    chat.submit("hi")
    wait_until(root, lambda: not chat.busy)
    assert chat.send_button.cget("text") == "Send  ➤"


def test_a_bug_while_asking_never_leaves_the_chat_on_wait(root: tk.Toplevel, temporary_activity_log: Path) -> None:
    """AP-36: any bug while asking (not only a BrainError) is shown and logged, and typing works again.
    Real case, 2026-11-30: the note about a done hand-over card crashed with a TypeError (AP-35)."""
    def buggy_brain(question: str, session_id: str | None) -> Reply:
        raise TypeError("object of type 'bool' has no len()")

    chat = ChatView(root, buggy_brain)
    chat.submit("go on")
    wait_until(root, lambda: not chat.busy)
    assert "unexpected problem (TypeError" in transcript(chat)
    assert '"panel_error"' in temporary_activity_log.read_text(encoding="utf-8")


def test_in_a_call_a_card_that_cannot_be_shown_never_breaks_the_call_or_hanging_up(
        root: tk.Toplevel, write_sandbox: Path, fake_windows: dict) -> None:
    """AP-27: Kairo still answers out loud and listens again; ONE hang-up really ends the call."""
    good, unknown = approvals.create("delete", {"paths": ["Docs/notes.txt"]}), card_from_a_newer_kairo()
    fake = FakeVoice(heard=["clean my downloads"])
    app = KairoApp(root, ask_function=lambda question, session_id, spoken=False: Reply("Two cards.", "s",
                                                                                       [good, unknown]),
                   voice_factory=lambda: fake)
    app.launcher.window.withdraw()
    app.choose_mode("Call")
    wait_until(root, lambda: fake.spoken == ["Two cards."])  # answered out loud, and listening again
    assert not app.chat.busy
    assert len(app.call_view.approval_area.winfo_children()) == 1  # the good card, and no half-built one
    app.call_view.end_clicked()
    assert app.tabs.winfo_manager() == "pack" and app.chat.mode == "chat"
    assert transcript(app.chat).count("Call ended") == 1
    assert good.id in app.chat.cards
    assert f"Approval {unknown.id} could not be shown here" in transcript(app.chat)


# ---------- The panel itself (A-08, A-09) ----------


def test_a_panel_error_is_logged_and_shown_never_lost(root: tk.Toplevel, temporary_activity_log: Path,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    """A-08: pythonw has no console, so an error in a window callback used to vanish (see DEVLOG)."""
    engine = root._root()
    monkeypatch.setattr(engine, "report_callback_exception", engine.report_callback_exception)  # put back after
    app = KairoApp(root, ask_function=lambda question, session_id: Reply("ok", "s"))
    app.launcher.window.withdraw()
    app.catch_errors()
    root.after(0, lambda: {}["move"])  # the real bug's error: KeyError: 'move'
    wait_until(root, lambda: "KeyError" in app.footer.cget("text"))
    [line] = [json.loads(text) for text in temporary_activity_log.read_text(encoding="utf-8").splitlines()
              if '"panel_error"' in text]
    assert line["error"] == "KeyError: 'move'" and line["status"] == "error"
    assert "test_dashboard_window.py" in line["where"]
    assert "right-click the K button" in app.footer.cget("text")


def test_newest_code_time_looks_only_at_kairos_code(tmp_path: Path) -> None:
    """A-09: agent, interfaces, servers and config.py count; docs and tests do not."""
    for name, when in [("agent/a.py", 100), ("servers/b.py", 300), ("config.py", 200), ("docs/c.py", 900),
                       ("tests/d.py", 900)]:
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("x")
        os.utime(path, (when, when))
    assert newest_code_time(tmp_path) == 300


def test_panel_says_once_when_kairo_was_updated(root: tk.Toplevel) -> None:
    """A-09: a panel that keeps running old code while the servers run new code was the real bug."""
    app = KairoApp(root, ask_function=lambda question, session_id: Reply("ok", "s"))
    app.launcher.window.withdraw()
    app.check_for_update()
    assert "updated" not in app.footer.cget("text")
    app.code_time -= 60  # as if Kairo's files changed after this panel started
    app.check_for_update()
    app.check_for_update()
    assert "Kairo was updated" in app.footer.cget("text")
    assert transcript(app.chat).count("Kairo was updated") == 1


def test_stop_and_resume_buttons(root: tk.Toplevel) -> None:
    """K-12: Stop latches (badge, button, a note in the chat); the same button is then Resume."""
    app = KairoApp(root, ask_function=lambda question, session_id: Reply("ok", "s"))
    app.launcher.window.withdraw()
    assert app.stop_button.cget("text") == "■  Stop"
    assert str(app.stop_button.cget("takefocus")) == "0"  # Enter or Space can never press it
    app.press_stop_button()
    app.refresh()
    assert killswitch.state().by == "panel"
    assert app.stop_button.cget("text") == "▶  Resume"
    assert app.badge.cget("text") == "■  Stopped"
    assert "Kairo stopped (the Stop button)" in app.chat.transcript.get("1.0", "end")
    app.press_stop_button()
    app.refresh()
    assert killswitch.is_stopped() is False and app.stop_button.cget("text") == "■  Stop"


def test_a_stop_from_elsewhere_shows_in_the_panel(root: tk.Toplevel) -> None:
    """The key or the terminal pressed it: the panel sees it within a second (its refresh)."""
    app = KairoApp(root, ask_function=lambda question, session_id: Reply("ok", "s"))
    app.launcher.window.withdraw()
    killswitch.stop("hotkey")
    app.refresh()
    assert app.stop_button.cget("text") == "▶  Resume"
    assert "Kairo stopped (the Ctrl+Alt+K key)" in app.chat.transcript.get("1.0", "end")


# ---------- "Wake up Kairo" (D-45) ----------


def wake_app(root: tk.Misc, heard: list[str], asked: list[str]) -> tuple[KairoApp, FakeVoice, list[int]]:
    """A panel whose 'user' says `heard`; its chime is counted, never played."""
    fake = FakeVoice(heard=heard)

    def brain(question: str, session_id: str | None, spoken: bool = False) -> Reply:
        asked.append(question)
        return Reply("Your battery is at 80%.", "s")

    app = KairoApp(root, ask_function=brain, voice_factory=lambda: fake)
    app.launcher.window.withdraw()
    chimes: list[int] = []
    app.play_chime = lambda: chimes.append(1)
    return app, fake, chimes


def on_top(window: tk.Misc) -> bool:
    return bool(int(window.attributes("-topmost")))


def ring(app: KairoApp) -> tuple[str, str]:
    """The K button's ring: (color, thickness)."""
    launcher = app.launcher
    return launcher.canvas.itemcget(launcher.ring, "outline"), launcher.canvas.itemcget(launcher.ring, "width")


def test_wake_up_kairo_calls_in_the_background_and_asks_what_followed(root: tk.Toplevel) -> None:
    """WK-02, WK-13: a chime and a call, but the panel stays hidden, so it never covers what Kairo does on my screen
    (pinned on top, it covered a full-screen video and Chrome, 2026-12-02). The K button's ring shows the call."""
    asked: list[str] = []
    app, fake, chimes = wake_app(root, ["Wake up Kairo, what's my battery?"], asked)
    normal_ring = ring(app)
    app.wakes.put(np.zeros(SAMPLE_RATE, dtype=np.float32))  # as the listener's thread does
    app.check_wake()
    wait_until(root, lambda: fake.spoken and ring(app)[0] == COLORS["accent_light"])  # listening again
    assert asked == ["what's my battery?"] and fake.spoken == ["Your battery is at 80%."]
    assert chimes == [1] and app.chat.mode == "call"
    assert root.state() == "withdrawn" and not on_top(root)
    assert float(ring(app)[1]) > float(normal_ring[1])  # thicker during a call
    assert "You said “Wake up Kairo”" in transcript(app.chat)
    app.toggle_panel()  # a click on K shows the call screen
    assert root.state() != "withdrawn" and app.call_view.winfo_manager() == "pack"
    app.hang_up()
    assert app.chat.mode == "chat" and ring(app) == normal_ring


def test_if_the_panel_is_open_the_call_shows_there_but_never_pinned_on_top(root: tk.Toplevel) -> None:
    """WK-13"""
    app, _fake, _ = wake_app(root, [], [])
    app.show_panel()
    app.wake_up(np.zeros(SAMPLE_RATE, dtype=np.float32))
    assert root.state() != "withdrawn" and app.call_view.winfo_manager() == "pack" and not on_top(root)


def test_an_approval_in_a_background_call_comes_to_the_front_for_a_moment(
        root: tk.Toplevel, write_sandbox: Path, fake_windows: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """WK-13, D-25: a card needs my click, so the panel comes above every window, then lets go (it stays in
    front until I click elsewhere, and Kairo can bring Chrome forward again)."""
    monkeypatch.setattr(desktop_app, "FRONT_MS", 50)
    app, _fake, _ = wake_app(root, [], [])
    app.wake_up(np.zeros(SAMPLE_RATE, dtype=np.float32))
    assert root.state() == "withdrawn"
    app.chat.show_approval(approvals.create("delete", {"paths": ["Docs/notes.txt"]}))
    assert root.state() != "withdrawn" and on_top(root)
    assert len(app.call_view.approval_area.winfo_children()) == 1
    wait_until(root, lambda: not on_top(root))
    assert root.state() != "withdrawn"


def test_the_phrase_alone_starts_a_call_that_listens(root: tk.Toplevel) -> None:
    """WK-01: nothing after the phrase: the call listens for my question."""
    asked: list[str] = []
    app, fake, _ = wake_app(root, ["Wake up Kairo."], asked)
    app.wake_up(np.zeros(SAMPLE_RATE, dtype=np.float32))
    wait_until(root, lambda: fake.listens == 1)
    assert asked == [] and fake.hears == 1 and app.chat.mode == "call"


def test_wake_up_is_ignored_while_kairo_is_busy_or_stopped(root: tk.Toplevel) -> None:
    """WK-08, WK-13: the listener is told Kairo is not free; a wake that slips through changes nothing."""
    app, fake, chimes = wake_app(root, [], [])
    assert app.kairo_is_free()
    app.choose_mode("Call")
    assert not app.kairo_is_free()
    app.wake_up(np.zeros(SAMPLE_RATE, dtype=np.float32))
    assert chimes == [] and fake.hears == 0
    app.hang_up()
    assert app.kairo_is_free()
    app.chat.busy = True  # an answer is coming
    assert not app.kairo_is_free()
    app.chat.busy = False
    killswitch.stop("panel")
    app.wake_up(np.zeros(SAMPLE_RATE, dtype=np.float32))
    assert chimes == [] and app.chat.mode == "chat"


def test_kairo_stop_in_a_call_presses_the_kill_switch_and_hangs_up(root: tk.Toplevel) -> None:
    """K-22: the call hears "Kairo stop": the switch is pressed by "voice", nothing goes to the AI, and the panel
    (its next refresh) hangs up and says who stopped Kairo."""
    asked: list[str] = []
    app, fake, _ = wake_app(root, ["Kairo, stop!"], asked)
    app.choose_mode("Call")
    wait_until(root, killswitch.is_stopped)
    app.refresh()
    assert asked == [] and killswitch.state().by == "voice"
    assert app.chat.mode == "chat" and fake.stops >= 1
    assert 'Kairo stopped (saying "Kairo stop")' in app.chat.transcript.get("1.0", "end")


def test_the_built_in_mic_is_free_only_when_no_call_or_voice_question_listens(root: tk.Toplevel) -> None:
    """K-23: Chat (even while an answer comes): free. A Voice question recording: not. A call: only when its own
    mic is closed while it thinks (since D-63 a call listens while it works, so that is rare), never while it
    listens or while I muted it."""
    app, _, _ = wake_app(root, [], [])
    chat = app.chat
    assert app.mic_is_free()
    chat.busy = True  # a typed question is being answered: "Kairo stop" must be heard now
    assert app.mic_is_free() and not app.kairo_is_free()
    chat.busy, chat.voice_busy = False, True
    assert not app.mic_is_free()
    chat.voice_busy = False
    chat.mode, chat.listening = "call", True
    assert not app.mic_is_free()
    chat.listening, chat.busy = False, True  # the call is thinking
    assert app.mic_is_free()
    chat.muted = True
    assert not app.mic_is_free()
    chat.mode, chat.busy, chat.muted = "chat", False, False


def test_the_k_button_shows_the_wake_word_and_my_switch(root: tk.Toplevel, temporary_activity_log: Path) -> None:
    """WK-13: a green dot while it listens; the menu says what it is doing; my switch turns it off."""
    app = KairoApp(root, ask_function=lambda question, session_id: Reply("ok", "s"))
    launcher = app.launcher
    launcher.window.withdraw()
    assert launcher.canvas.itemcget(launcher.wake_dot, "state") == "hidden"
    assert "config.py" in launcher.menu.entrycget(WAKE_STATUS_ENTRY, "label")  # tests never start the real one
    listener = SimpleNamespace(listening=True, status="Listening for \u201cWake up Kairo\u201d (Microphone Array).",
                               enabled=True)
    app.wake = listener
    app.refresh()
    assert launcher.canvas.itemcget(launcher.wake_dot, "state") == "normal"
    assert launcher.menu.entrycget(WAKE_STATUS_ENTRY, "label") == listener.status
    launcher.menu.invoke(WAKE_STATUS_ENTRY + 1)  # my click on "Listen for “Wake up Kairo”"
    assert listener.enabled is False and launcher.wake_on.get() is False
    listener.listening, listener.status = False, "Not listening: you turned it off."
    app.refresh()
    assert launcher.canvas.itemcget(launcher.wake_dot, "state") == "hidden"
    assert json.loads(temporary_activity_log.read_text(encoding="utf-8").splitlines()[-1])["on"] is False


# ---------- A call keeps listening while Kairo works (V-56 to V-58, D-63) ----------


def slow_brain(asked: list[str]) -> Callable[..., Reply]:
    def brain(question: str, session_id: str | None, spoken: bool = False) -> Reply:
        asked.append(question)
        time.sleep(0.4)  # Kairo works for a moment: time to say something else meanwhile
        return Reply(f"Done: {question}.", "s")
    return brain


def test_what_i_say_while_kairo_works_is_asked_right_after(root: tk.Toplevel) -> None:
    """V-56: the mic stays open while Kairo works; what I say is shown at once, Kairo says it got it, and it is
    asked right after the current answer (never dropped, never mixed into the running task)."""
    asked: list[str] = []
    fake = FakeVoice(heard=["find my resume", "and open it"], talks_while_working=True)
    chat = ChatView(root, slow_brain(asked), voice_factory=lambda: fake)
    chat.set_mode("call")
    wait_until(root, lambda: len(fake.spoken) == 2)
    assert asked == ["find my resume", "and open it"]
    assert fake.spoken == ["Done: find my resume.", "Done: and open it."]
    assert "Got it, right after this." in fake.said
    assert "right after the current task" in transcript(chat)
    assert all(fake.mic_kept_open) and chat.listening
    chat.end_call()


def test_hanging_up_drops_what_was_waiting(root: tk.Toplevel) -> None:
    """V-57: "bye" while Kairo works hangs up; what waited is never asked (the same after the kill switch)."""
    asked: list[str] = []
    fake = FakeVoice(heard=["find my resume", "and open it", "bye"], talks_while_working=True)
    chat = ChatView(root, slow_brain(asked), voice_factory=lambda: fake)
    chat.set_mode("call")
    wait_until(root, lambda: "Call ended" in transcript(chat))
    wait_until(root, lambda: not chat.busy)
    assert asked == ["find my resume"] and chat.next_questions == []


def test_muted_means_not_listening_even_while_kairo_works(root: tk.Toplevel) -> None:
    """V-58: Mute turns the mic off; nothing is heard until I unmute, then it listens again at once."""
    asked: list[str] = []
    fake = FakeVoice(heard=["find my resume"], talks_while_working=True)
    chat = ChatView(root, slow_brain(asked), voice_factory=lambda: fake)
    chat.set_mode("call")
    wait_until(root, lambda: chat.busy)
    chat.toggle_mute()
    listens = fake.listens
    wait_until(root, lambda: not chat.busy)
    assert fake.mic_offs == 1 and fake.listens == listens  # the answer does not open the mic
    chat.toggle_mute()
    assert fake.listens == listens + 1 and chat.listening
    chat.end_call()


# ---------- Sending waits a countdown I can cancel (CD-10 to CD-14, D-64) ----------


def send_in_background(seconds: float = 3.0, what: str = "Click “Send” on whatsapp.com",
                       detail: str = "hi rahul") -> list[bool]:
    """A tool's countdown, in the background like the MCP server's; True = it went, False = my no."""
    answers: list[bool] = []
    threading.Thread(target=lambda: answers.append(countdown.wait(what, detail=detail, seconds=seconds)),
                     daemon=True).start()
    return answers


def test_a_waiting_send_shows_a_bar_and_cancel_stops_it(root: tk.Toplevel) -> None:
    """CD-10: "Sending in 3..." with what and the text; my Cancel click: nothing is sent, the bar goes."""
    chat = ChatView(root, lambda question, session_id: Reply("ok", "s"))
    answers = send_in_background()
    wait_until(root, lambda: chat._bar_shown)
    shown = chat.countdown_label.cget("text")
    assert "Sending in" in shown and "Click “Send” on whatsapp.com" in shown and "hi rahul" in shown
    assert chat.cancel_button.cget("takefocus") == 0  # Enter in the chat can never press it
    chat.cancel_button.invoke()
    wait_until(root, lambda: answers == [False] and not chat._bar_shown)
    assert "not sent" in transcript(chat)


def test_without_my_no_it_goes_and_the_bar_goes_away(root: tk.Toplevel) -> None:
    """CD-11"""
    chat = ChatView(root, lambda question, session_id: Reply("ok", "s"))
    answers = send_in_background(seconds=0.5)
    wait_until(root, lambda: answers == [True])
    wait_until(root, lambda: not chat._bar_shown)


def test_in_a_call_kairo_says_it_once_and_a_short_no_cancels(root: tk.Toplevel) -> None:
    """CD-12: said once, without the word "no" (its echo must never cancel it); my "no" while I am still
    talking (the live words) cancels it at once."""
    fake = FakeVoice()
    chat = ChatView(root, lambda question, session_id, spoken=False: Reply("ok", "s"), voice_factory=lambda: fake)
    chat.set_mode("call")
    answers = send_in_background()
    wait_until(root, lambda: any(said.startswith("Sending in") for said in fake.said))
    root.after(400)
    root.update()
    assert [said for said in fake.said if said.startswith("Sending")] == ["Sending in 3."]
    fake.events.put(("partial", "no"))
    wait_until(root, lambda: answers == [False])
    chat.end_call()


def test_in_a_call_a_whole_no_sentence_is_never_a_new_question(root: tk.Toplevel) -> None:
    """CD-13: "nahi" heard while a send counts down cancels it, and is not asked, queued or a hang-up."""
    asked: list[str] = []
    fake = FakeVoice()
    chat = ChatView(root, lambda question, session_id, spoken=False: asked.append(question) or Reply("ok", "s"),
                    voice_factory=lambda: fake)
    chat.set_mode("call")
    answers = send_in_background()
    wait_until(root, lambda: chat.counting)
    fake.events.put(("heard", "nahi"))
    wait_until(root, lambda: answers == [False])
    fake.events.put(("heard", "No."))  # the same "no", finished after the countdown ended: still not a question
    root.after(300)
    root.update()
    assert asked == [] and chat.next_questions == [] and chat.mode == "call"
    chat.end_call()


def test_another_voice_may_stop_or_cancel_but_never_ask(root: tk.Toplevel) -> None:
    """VL-16 (D-66): another person in the room: a question is ignored (never asked or queued), their "no" cancels
    a send, and their "Kairo stop" presses the kill switch."""
    asked: list[str] = []
    fake = FakeVoice()
    chat = ChatView(root, lambda question, session_id, spoken=False: asked.append(question) or Reply("ok", "s"),
                    voice_factory=lambda: fake)
    chat.set_mode("call")
    fake.events.put(("someone", "open youtube and play my song"))
    root.after(300)
    root.update()
    assert asked == [] and chat.next_questions == [] and "Another voice" in chat.voice_status.cget("text")
    answers = send_in_background()
    wait_until(root, lambda: chat.counting)
    fake.events.put(("someone", "nahi"))
    wait_until(root, lambda: answers == [False])
    fake.events.put(("someone", "Kairo, stop!"))
    wait_until(root, killswitch.is_stopped)
    assert asked == []
    chat.end_call()


def test_the_k_button_counts_down_and_a_click_cancels(root: tk.Toplevel) -> None:
    """CD-14: with the panel hidden I still see it: the K turns red and shows the seconds."""
    app = KairoApp(root, ask_function=lambda question, session_id: Reply("ok", "s"))
    app.launcher.window.withdraw()
    answers = send_in_background()
    wait_until(root, lambda: app.launcher.counting)
    assert app.launcher.canvas.itemcget(app.launcher.letter, "text") in {"1", "2", "3"}
    assert app.launcher.canvas.itemcget(app.launcher.ring, "fill") == COLORS["refused"]
    app.launcher._dragged = False
    app.launcher._release(None)  # type: ignore[arg-type]
    wait_until(root, lambda: answers == [False])
    wait_until(root, lambda: not app.launcher.counting)
    assert app.launcher.canvas.itemcget(app.launcher.letter, "text") == "K"
    assert root.state() == "withdrawn"  # the click cancelled; it did not open the panel
