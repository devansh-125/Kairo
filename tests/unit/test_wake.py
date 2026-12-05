"""Unit tests for "Wake up Kairo" and "Kairo stop" (interfaces/wake.py, D-45, D-56). Cases WK-01 to WK-14 and
K-17 to K-22 in TEST_CASES.md.

The listener runs with a FAKE microphone, Whisper and speech gate: no test opens my real mic. Two canaries use
real parts on purpose: the soundcard helpers that find the built-in mic (they only read the list of mics), and
Whisper small.en on a sentence made by Windows' voice (nothing is played or recorded).
"""

import ctypes
import json
import re
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import pytest

from agent import killswitch
from interfaces import voice, wake
from interfaces.voice import (
    CHUNK_SAMPLES,
    CHUNK_SECONDS,
    MODEL_MISSING,
    SAMPLE_RATE,
    Transcriber,
    VoiceError,
)
from interfaces.wake import (
    COMPUTER_CONTAINER,
    NO_BUILT_IN_MIC,
    WAKE_MODEL,
    WakeListener,
    after_wake,
    built_in_microphone,
    is_kill_phrase,
    sentences,
    windows_locked,
    words_after_wake,
)

VOICE, QUIET = 1.0, 0.0


def piece(value: float) -> np.ndarray:
    return np.full(CHUNK_SAMPLES, value, dtype=np.float32)


def sound(seconds: float, value: float = VOICE) -> list[np.ndarray]:
    """0.1 s pieces of a voice (1.0) or of quiet (0.0)."""
    return [piece(value) for _ in range(round(seconds / CHUNK_SECONDS))]


class FakeGate:
    """Silero's answer, decided by the test: a piece of 1.0 is a person talking."""

    def is_speech(self, chunk: np.ndarray) -> bool:
        return bool(chunk.max() > 0.5)


class FakeMicrophone:
    """Plays a script of 0.1 s pieces, then stays quiet (a silent room) until told to stop.
    `errors` are raised one per opening, like a mic that fails and then works again."""

    def __init__(self, script: list[np.ndarray] | None = None, errors: list[Exception] | None = None) -> None:
        self.script = list(script or [])
        self.errors = list(errors or [])
        self.opens = 0
        self.is_open = False

    def chunks(self, stop_event: threading.Event) -> Iterator[np.ndarray]:
        self.opens += 1
        if self.errors:
            raise self.errors.pop(0)
        self.is_open = True
        while not stop_event.is_set():
            yield self.script.pop(0) if self.script else piece(QUIET)
            time.sleep(0.001)

    def close(self) -> None:
        self.is_open = False


class FakeWhisper:
    """Writes the given texts, one per sentence, and remembers how much sound it was given."""

    def __init__(self, *texts: str, on_transcribe: Callable[[], None] = lambda: None) -> None:
        self.texts = list(texts)
        self.seconds: list[float] = []
        self.on_transcribe = on_transcribe
        self.model_name, self.device = "small.en", "GPU"
        self.missing = False

    def load(self) -> None:
        if self.missing:
            raise VoiceError(MODEL_MISSING)

    def transcribe(self, audio: np.ndarray) -> str:
        self.seconds.append(round(len(audio) / SAMPLE_RATE, 2))
        self.on_transcribe()
        return self.texts.pop(0) if self.texts else ""


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """Waits of a second become a hundredth, so the tests run fast."""
    monkeypatch.setattr(wake, "PAUSED_CHECK_SECONDS", 0.01)
    monkeypatch.setattr(wake, "RETRY_SECONDS", 0.01)


def listener(microphone: FakeMicrophone, whisper: FakeWhisper, woke: list[np.ndarray] | None = None,
             **options: object) -> WakeListener:
    return WakeListener(on_wake=(woke if woke is not None else []).append, microphone=microphone,
                        transcriber=whisper, gate=FakeGate(), locked=options.pop("locked", lambda: False),
                        **options)  # type: ignore[arg-type]


def wait_for(condition: Callable[[], bool], seconds: float = 5.0) -> None:
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.01)
    assert condition(), "timed out"


def log_lines(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


# ---------- The phrase (WK-01 to WK-04) ----------


@pytest.mark.parametrize(("heard", "rest"), [
    ("Wake up Kairo.", ""),                                     # WK-01
    ("Wake up, Kairo!", ""),
    ("wake-up kairo", ""),
    ("Wakeup Kairo", ""),
    ("Wake up Kairo, what's my battery?", "what's my battery?"),  # WK-02
    ("Wake up Kairo. What's my battery?", "What's my battery?"),
    ("Wake up Cairo", ""),                                      # WK-03: how Whisper wrote Windows' voices
    ("Wake up, Kiro.", ""),
    ("OK. Wake up, Kairo.", ""),
    ("Hey wake up Caro", ""),
    ("Okay, wake up, Carol.", ""),
    ("  Hey, hey, wake up Kairos, open YouTube", "open YouTube"),
])
def test_the_phrase_wakes_kairo_and_keeps_what_followed(heard: str, rest: str) -> None:
    assert after_wake(heard) == rest


@pytest.mark.parametrize("heard", [
    "I wake up at 6 every day.", "Kairo is the capital of Egypt.", "This is your wake-up call.",
    "Don't wake up Kairo.", "Please don't wake up the baby.", "I said wake up Kairo", "Wake up.", "wake up",
    "Wake up Carolina", "Kairo", "",
])
def test_anything_else_never_wakes_kairo(heard: str) -> None:
    """WK-04: the phrase must START what someone says; only small words like "hey" may come first."""
    assert after_wake(heard) is None


def test_the_first_question_is_what_followed_the_phrase() -> None:
    """WK-02: if the call's own Whisper wrote the phrase another way (or in Hindi), the whole sentence is asked."""
    assert words_after_wake("Wake up Kairo, open YouTube") == "open YouTube"
    assert words_after_wake("Wake up Kairo.") == ""
    assert words_after_wake("वेक अप कायरो, बैटरी कितनी है?") == "वेक अप कायरो, बैटरी कितनी है?"


# ---------- "Kairo stop" (D-56: K-17, K-18) ----------


@pytest.mark.parametrize("heard", [
    "Kairo stop.", "Kairo, stop!", "Stop, Kairo.", "stop kairo", "Kairo stop stop", "Stop stop Kairo!",
    "Hey Kairo, stop now.", "Kairo, please stop.", "Kairo stop everything.", "OK Kairo, stop it right now.",
    "Cairo, stop.", "Kiro stop", "Carol, stop!",   # how Whisper wrote Windows' voices (WK-03)
])
def test_kairo_stop_is_the_kill_phrase(heard: str) -> None:
    """K-17: the name and "stop", in either order, as the whole sentence."""
    assert is_kill_phrase(heard)


@pytest.mark.parametrize("heard", [
    "Kairo, stop the music.", "Stop the download, Kairo will do it later", "Don't stop Kairo.", "stop",
    "Stop talking.", "Kairo", "Kairo stopwatch", "Wake up Kairo, stop", "Kairo is a nonstop city", "",
])
def test_anything_else_is_not_the_kill_phrase(heard: str) -> None:
    """K-18: a request with "stop" in it, plain "stop" (in a call it hangs up), or a longer sentence never stops
    everything."""
    assert not is_kill_phrase(heard)


# ---------- Cutting sound into sentences (WK-06) ----------


def cut(*parts: list[np.ndarray]) -> list[np.ndarray]:
    return list(sentences([chunk for part in parts for chunk in part], FakeGate()))


def test_silence_and_a_click_are_never_a_sentence() -> None:
    assert cut(sound(3, QUIET)) == []
    assert cut(sound(1, QUIET), sound(0.2), sound(1, QUIET)) == []  # under 0.4 s of voice


def test_a_short_pause_does_not_cut_a_sentence_and_the_start_is_kept() -> None:
    found = cut(sound(1, QUIET), sound(1), sound(0.5, QUIET), sound(1), sound(1, QUIET))
    assert len(found) == 1
    assert len(found[0]) == 37 * CHUNK_SAMPLES  # 0.4 s before + 1 s + 0.5 s pause + 1 s + 0.8 s after
    assert not found[0][:4 * CHUNK_SAMPLES].any() and found[0][4 * CHUNK_SAMPLES:5 * CHUNK_SAMPLES].all()


def test_two_sentences_a_second_apart_are_two() -> None:
    assert len(cut(sound(1), sound(1, QUIET), sound(1), sound(1, QUIET))) == 2


def test_a_sentence_stops_at_30_seconds() -> None:
    found = cut(sound(31))
    assert [len(sentence) for sentence in found] == [300 * CHUNK_SAMPLES]


# ---------- The laptop's own mic (WK-11) ----------

ARRAY = "Microphone Array (Intel® Smart Sound Technology for Digital Microphones)"
BUDS = "Headset (Galaxy Buds2 Pro)"
INPUTS = [(0, "Microsoft Sound Mapper - Input"), (1, BUDS), (2, "Microphone (Realtek(R) Audio)"),
          (3, "Microphone Array (Intel® Smart ")]  # Windows' old names stop at 31 letters


def test_the_built_in_mic_array_is_chosen_never_the_earbuds() -> None:
    endpoints = [(BUDS, "6f1c3c0e-0d6b-4b8e-9d1e-1f2a3b4c5d6e"), ("Microphone (Realtek(R) Audio)", COMPUTER_CONTAINER),
                 (ARRAY, COMPUTER_CONTAINER)]
    assert built_in_microphone(lambda: endpoints, lambda: INPUTS) == (3, ARRAY)


def test_without_a_built_in_mic_the_wake_word_is_off() -> None:
    """Earbuds, and a mic whose container Kairo could not read, never count as built in."""
    with pytest.raises(VoiceError, match="no built-in microphone"):
        built_in_microphone(lambda: [(BUDS, "6f1c3c0e-0d6b-4b8e-9d1e-1f2a3b4c5d6e"), (ARRAY, "")], lambda: INPUTS)
    with pytest.raises(VoiceError, match="no built-in microphone"):  # Windows has it, but it cannot be opened
        built_in_microphone(lambda: [(ARRAY, COMPUTER_CONTAINER)], lambda: [(1, BUDS)])


def test_the_real_mic_list_can_still_be_read() -> None:
    """WK-11 canary: soundcard's Windows helpers that read a mic's container still work (it has no public way)."""
    endpoints = wake._microphone_endpoints()
    if not endpoints:
        pytest.skip("this PC has no active microphone")
    containers = [container for _, container in endpoints]
    assert all(container == "" or re.fullmatch(r"[0-9a-f-]{36}", container) for container in containers)
    assert any(containers), "no container could be read: did a new soundcard version change its helpers?"
    if COMPUTER_CONTAINER in containers:
        index, name = built_in_microphone()
        assert isinstance(index, int) and name


# ---------- Is Windows locked? (WK-10) ----------


def answer_with(monkeypatch: pytest.MonkeyPatch, flags: int, works: bool = True) -> None:
    """Pretend Windows' session query, answering with these lock flags."""
    info = wake._SessionInfoEx(Level=1)
    info.Data.SessionFlags = flags

    def query(_server: object, _session: object, _kind: object, pointer: object, _size: object) -> int:
        pointer._obj.contents = info  # type: ignore[attr-defined]
        return int(works)

    monkeypatch.setattr(ctypes.windll.wtsapi32, "WTSQuerySessionInformationW", query)
    monkeypatch.setattr(ctypes.windll.wtsapi32, "WTSFreeMemory", lambda pointer: None)


def test_locked_unlocked_and_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    assert isinstance(windows_locked(), bool)  # the real question works on this PC
    answer_with(monkeypatch, flags=1)
    assert windows_locked() is False
    answer_with(monkeypatch, flags=0)
    assert windows_locked() is True
    answer_with(monkeypatch, flags=-1)  # Windows does not know: Kairo does not listen
    assert windows_locked() is True
    answer_with(monkeypatch, flags=1, works=False)
    assert windows_locked() is True


# ---------- The listener (WK-05, WK-07 to WK-10, WK-12) ----------


def test_the_phrase_wakes_kairo_with_the_whole_sentence(temporary_activity_log: Path) -> None:
    """WK-02, WK-05: Whisper reads only the first 3 s; the panel gets all of it; the call then has the mic."""
    microphone = FakeMicrophone(sound(1, QUIET) + sound(4) + sound(1, QUIET) + sound(1) + sound(1, QUIET))
    whisper = FakeWhisper("Wake up Kairo, what's my battery?", "Wake up Kairo.")
    woke: list[np.ndarray] = []
    kairo = listener(microphone, whisper, woke)
    kairo.start()
    wait_for(lambda: woke and not microphone.is_open)
    time.sleep(0.2)
    kairo.close()
    assert [round(len(sentence) / SAMPLE_RATE, 1) for sentence in woke] == [5.2]  # never twice from one call
    assert whisper.seconds == [3.0]
    lines = log_lines(temporary_activity_log)
    assert [line["action"] for line in lines] == ["ready", "woke"]
    assert "battery" not in temporary_activity_log.read_text(encoding="utf-8")


def test_what_the_room_says_is_never_kept_or_logged(temporary_activity_log: Path) -> None:
    """WK-07: sentences without the phrase are dropped at once, and Kairo goes on listening."""
    microphone = FakeMicrophone(sound(1) + sound(1, QUIET) + sound(1) + sound(1, QUIET))
    whisper = FakeWhisper("my bank PIN is 4321", "call mom at five")
    woke: list[np.ndarray] = []
    kairo = listener(microphone, whisper, woke)
    kairo.start()
    wait_for(lambda: len(whisper.seconds) == 2)
    assert kairo.listening
    kairo.close()
    assert woke == []
    log = temporary_activity_log.read_text(encoding="utf-8")
    assert "4321" not in log and "mom" not in log
    assert [line["action"] for line in log_lines(temporary_activity_log)] == ["ready"]


def test_never_listens_while_a_call_has_the_mic_or_turned_off() -> None:
    """WK-08 (changed by D-56): while a call or a Voice question has its own mic, this mic is closed and Whisper
    never runs; it listens again when the mic is free. My menu switch turns it off."""
    mic_free = {"now": False}
    microphone = FakeMicrophone()
    whisper = FakeWhisper()
    kairo = listener(microphone, whisper, mic_is_free=lambda: mic_free["now"])
    kairo.start()
    wait_for(lambda: "has the mic" in kairo.status)
    time.sleep(0.05)
    assert microphone.opens == 0 and whisper.seconds == []
    mic_free["now"] = True
    wait_for(lambda: kairo.listening and microphone.is_open)
    assert "“Wake up Kairo” and “Kairo stop”" in kairo.status
    kairo.enabled = False  # my menu switch
    wait_for(lambda: "turned it off" in kairo.status and not microphone.is_open)
    kairo.close()


def test_while_kairo_works_only_kairo_stop_counts(temporary_activity_log: Path) -> None:
    """K-19: busy: "Wake up Kairo" and the room are dropped (never logged); "Kairo stop" presses the switch at
    once, by "voice"; the log has the action, never the words; then the mic closes, like for any stop."""
    microphone = FakeMicrophone(sound(1) + sound(1, QUIET) + sound(1) + sound(1, QUIET) + sound(1) + sound(1, QUIET))
    whisper = FakeWhisper("Wake up Kairo, open YouTube", "my bank PIN is 4321", "Kairo, stop!")
    woke: list[np.ndarray] = []
    kairo = listener(microphone, whisper, woke, may_listen=lambda: False)
    kairo.start()
    wait_for(lambda: "only for “Kairo stop”" in kairo.status)
    wait_for(lambda: killswitch.is_stopped() and not microphone.is_open)
    kairo.close()
    assert woke == [] and killswitch.state().by == "voice"
    log = temporary_activity_log.read_text(encoding="utf-8")
    assert "4321" not in log and "YouTube" not in log and "stop!" not in log
    assert [line["action"] for line in log_lines(temporary_activity_log) if line["event"] == "wake"] == ["ready", "stop"]


def test_kairo_stop_also_works_while_kairo_is_free() -> None:
    """K-20: like the Stop button, it latches even when nothing runs; it never wakes Kairo."""
    woke: list[np.ndarray] = []
    microphone = FakeMicrophone(sound(1) + sound(1, QUIET))
    kairo = listener(microphone, FakeWhisper("Stop, Kairo."), woke)
    kairo.start()
    wait_for(lambda: killswitch.is_stopped() and "stopped" in kairo.status)
    kairo.close()
    assert woke == [] and killswitch.state().by == "voice"


def test_a_voice_can_never_resume_kairo() -> None:
    """K-21: anyone in the room (or a video) may stop Kairo, but starting again needs my hand."""
    killswitch.stop("voice")
    with pytest.raises(killswitch.KillSwitchError, match="never a voice"):
        killswitch.resume("voice")
    assert killswitch.is_stopped()
    assert 'saying "Kairo stop"' in killswitch.message()


def test_the_kill_switch_closes_the_mic_until_resume() -> None:
    """WK-09: stopped means not listening; Resume lets it listen again."""
    killswitch.stop("panel")
    microphone = FakeMicrophone()
    kairo = listener(microphone, FakeWhisper())
    kairo.start()
    wait_for(lambda: "stopped" in kairo.status)
    time.sleep(0.05)
    assert microphone.opens == 0
    killswitch.resume("panel")
    wait_for(lambda: kairo.listening and microphone.is_open)
    kairo.close()


def test_a_phrase_from_before_a_stop_never_wakes_kairo() -> None:
    """WK-09: the kill switch is pressed while Whisper is still reading the phrase."""
    woke: list[np.ndarray] = []
    whisper = FakeWhisper("Wake up Kairo", on_transcribe=lambda: killswitch.stop("hotkey"))
    kairo = listener(FakeMicrophone(sound(1) + sound(1, QUIET)), whisper, woke)
    kairo.start()
    wait_for(lambda: whisper.seconds and "stopped" in kairo.status)
    kairo.close()
    assert woke == []


def test_never_listens_while_windows_is_locked() -> None:
    """WK-10"""
    microphone = FakeMicrophone()
    kairo = listener(microphone, FakeWhisper(), locked=lambda: True)
    kairo.start()
    wait_for(lambda: "locked" in kairo.status)
    time.sleep(0.05)
    kairo.close()
    assert microphone.opens == 0


def test_a_broken_mic_is_tried_again_and_logged_once(temporary_activity_log: Path) -> None:
    """WK-12: a mic that stops (sleep, unplugged) never ends the listener, and the log is not flooded."""
    problem = VoiceError("The microphone stopped sending sound. Is it still connected?")
    microphone = FakeMicrophone(errors=[problem, problem, problem])
    kairo = listener(microphone, FakeWhisper())
    kairo.start()
    wait_for(lambda: kairo.listening and microphone.is_open)
    kairo.close()
    off = [line for line in log_lines(temporary_activity_log) if line["action"] == "off"]
    assert [(line["status"], line["reason"]) for line in off] == [("error", str(problem))]


@pytest.mark.parametrize("missing", ["mic", "model"])
def test_no_mic_or_no_model_turns_only_the_wake_word_off(missing: str, temporary_activity_log: Path) -> None:
    """WK-12: the listener ends with a clear reason; nothing is raised into the panel."""
    def no_mic() -> tuple[int, str]:
        raise VoiceError(NO_BUILT_IN_MIC)

    whisper = FakeWhisper()
    whisper.missing = missing == "model"
    kairo = WakeListener(on_wake=lambda sentence: None, transcriber=whisper, gate=FakeGate(), locked=lambda: False,
                         microphone=None if missing == "mic" else FakeMicrophone(), find_microphone=no_mic)
    kairo.start().join(timeout=5)
    expected = NO_BUILT_IN_MIC if missing == "mic" else MODEL_MISSING
    assert kairo.status.startswith("“Wake up Kairo” is off") and expected in kairo.status
    assert not kairo.listening
    assert [line["reason"] for line in log_lines(temporary_activity_log)] == [expected]


# ---------- Real Whisper (WK-14) ----------


def said_by_windows(text: str) -> np.ndarray:
    """Windows' own voice saying `text`, at 16 kHz, with 0.5 s of quiet before and after. Nothing is played."""
    audio, rate = voice.Speaker()._synthesize(text)
    at_16k = np.interp(np.arange(0, len(audio), rate / SAMPLE_RATE), np.arange(len(audio)), audio)
    quiet = np.zeros(SAMPLE_RATE // 2)
    return np.concatenate([quiet, at_16k, quiet]).astype(np.float32)


@pytest.mark.skipif(not voice._cached_model(WAKE_MODEL), reason="Whisper small.en is not downloaded")
def test_the_real_whisper_hears_the_phrase_and_the_question() -> None:
    whisper = Transcriber(WAKE_MODEL)
    question = said_by_windows("Wake up Kairo, what's my battery?")
    assert after_wake(whisper.transcribe(question[:int(wake.CHECK_SECONDS * SAMPLE_RATE)])) is not None
    assert "battery" in words_after_wake(whisper.transcribe(question)).lower()
    assert after_wake(whisper.transcribe(said_by_windows("I wake up at six every day."))) is None


@pytest.mark.skipif(not voice._cached_model(WAKE_MODEL), reason="Whisper small.en is not downloaded")
def test_the_real_whisper_hears_kairo_stop() -> None:
    """K-17 with the real small.en: Windows' voice saying it, the way a person would, is the kill phrase;
    a request with "stop" in it is not."""
    whisper = Transcriber(WAKE_MODEL)
    for said in ("Kairo, stop!", "Stop, Kairo."):
        heard = whisper.transcribe(said_by_windows(said)[:int(wake.CHECK_SECONDS * SAMPLE_RATE)])
        assert is_kill_phrase(heard), f"Whisper wrote {heard!r}"
    assert not is_kill_phrase(whisper.transcribe(said_by_windows("Kairo, stop the music.")))
