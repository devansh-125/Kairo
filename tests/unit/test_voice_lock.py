"""Unit tests for the voice lock (D-66): only my voice asks; anyone in the room may stop; the speakers never count.

The speaker model is a FAKE: a sentence's sound is filled with one number that says whose voice it is, and the
fake model gives that voice's made-up 3 numbers. No test loads the real model, uses a mic or my real voiceprint
(the data folder is a temporary one, tests/conftest.py).
Tests: VL-01 to VL-13 in TEST_CASES.md.
"""

import threading
import time
from pathlib import Path

import numpy as np
import pytest

from agent import killswitch
from interfaces import voice, voice_lock
from interfaces.voice import (
    CHUNK_SAMPLES,
    SAMPLE_RATE,
    Microphone,
    Transcriber,
    VoiceSession,
)
from interfaces.voice_lock import VoiceLock, VoiceLockError, from_the_speakers
from tests.unit.test_wake import FakeGate, FakeWhisper, listener, sound, wait_for
from tests.unit.test_wake import FakeMicrophone as WakeMicrophone

ME, ME_TIRED, SOMEONE, SPEAKER_VOICE = 0.1, 0.15, 0.2, 0.3
VOICES = {ME: [1.0, 0.0, 0.0], ME_TIRED: [0.8, 0.6, 0.0], SOMEONE: [0.0, 1.0, 0.0], SPEAKER_VOICE: [0.3, 0.3, 0.9]}


class FakeStream:
    def __init__(self) -> None:
        self.sound = np.zeros(0, dtype=np.float32)

    def accept_waveform(self, rate: int, sound: np.ndarray) -> None:
        assert rate == SAMPLE_RATE
        self.sound = sound

    def input_finished(self) -> None:
        pass


class FakeExtractor:
    """CAM++'s place: the loudest number of the sound says whose voice it is."""

    def __init__(self) -> None:
        self.calls = 0

    def create_stream(self) -> FakeStream:
        return FakeStream()

    def compute(self, stream: FakeStream) -> list[float]:
        self.calls += 1
        return VOICES[round(float(np.max(stream.sound)), 2)]


def said(voice_value: float, seconds: float = 2.0) -> np.ndarray:
    return np.full(int(seconds * SAMPLE_RATE), voice_value, dtype=np.float32)


@pytest.fixture
def lock(tmp_path: Path) -> VoiceLock:
    """A voice lock that knows my voice."""
    voice_lock_now = VoiceLock(FakeExtractor(), tmp_path / "voiceprint.npy")
    voice_lock_now.enroll([said(ME), said(ME), said(ME_TIRED)])
    return voice_lock_now


# ---------- The voiceprint ----------


def test_without_a_voiceprint_the_lock_is_off(tmp_path: Path) -> None:
    """VL-01: every voice counts, as before; the model is not even loaded."""
    extractor = FakeExtractor()
    assert VoiceLock(extractor, tmp_path / "voiceprint.npy").is_me(said(SOMEONE)) is None
    assert extractor.calls == 0


def test_enrolling_saves_my_voiceprint(tmp_path: Path) -> None:
    """VL-02: saved in the data folder (AppData in real use), and each sentence's fit is reported."""
    lock_now = VoiceLock(FakeExtractor(), tmp_path / "voiceprint.npy")
    fits = lock_now.enroll([said(ME), said(ME), said(ME_TIRED)])
    assert lock_now.enrolled and (tmp_path / "voiceprint.npy").exists()
    assert len(fits) == 3 and min(fits) > 0.9
    assert voice_lock.voiceprint_file().parent == voice_lock.journal.data_dir()


@pytest.mark.parametrize(("sentences", "words"), [
    ([said(ME), said(ME)], "at least 3"),
    ([said(ME), said(ME), said(ME, 1.0)], "shorter"),
    ([said(ME), said(ME), said(SOMEONE)], "did not sound like the others"),
])
def test_a_bad_enrollment_is_refused(tmp_path: Path, sentences: list[np.ndarray], words: str) -> None:
    """VL-03: too few, too short, or another voice in the middle: nothing is saved."""
    lock_now = VoiceLock(FakeExtractor(), tmp_path / "voiceprint.npy")
    with pytest.raises(VoiceLockError, match=words):
        lock_now.enroll(sentences)
    assert not lock_now.enrolled


def test_my_voice_and_another_voice(lock: VoiceLock) -> None:
    """VL-04: me (also tired), someone else, a very short "no" of mine (a lower bar), and a click."""
    assert lock.is_me(said(ME)) is True
    assert lock.is_me(said(ME_TIRED)) is True
    assert lock.is_me(said(SOMEONE)) is False
    assert lock.is_me(said(ME_TIRED, 0.6)) is True
    assert lock.is_me(said(ME, 0.2)) is False


def test_forgetting_deletes_the_voiceprint(lock: VoiceLock) -> None:
    """VL-05"""
    assert lock.forget() is True
    assert not lock.enrolled and lock.is_me(said(SOMEONE)) is None
    assert lock.forget() is False


# ---------- Was it the speakers? ----------


def test_from_the_speakers() -> None:
    """VL-06: quiet speakers = a person; the speakers said the same words = the video; other words = a person."""
    playing = np.full(SAMPLE_RATE, 0.1, dtype=np.float32)
    assert not from_the_speakers("Kairo stop", np.zeros(SAMPLE_RATE, dtype=np.float32), lambda sound: "Kairo stop")
    assert not from_the_speakers("Kairo stop", np.zeros(0, dtype=np.float32), lambda sound: "Kairo stop")
    assert from_the_speakers("Kairo, stop!", playing, lambda sound: "and then he said kairo stop to the robot")
    assert not from_the_speakers("Kairo stop", playing, lambda sound: "subscribe to my channel")
    assert from_the_speakers("नहीं", playing, lambda sound: "उसने कहा नहीं")


def test_the_mic_remembers_what_the_speakers_played() -> None:
    """VL-07: the last seconds, piece by piece; nothing without echo cancel; forgotten when the mic closes."""
    microphone = Microphone(echo_cancel=False)
    assert microphone.played(5).size == 0
    for value in (0.1, 0.2, 0.3):
        microphone._played.append(np.full(CHUNK_SAMPLES, value, dtype=np.float32))
    last = microphone.played(0.2)
    assert len(last) == 2 * CHUNK_SAMPLES and last[0] == pytest.approx(0.2)
    microphone.close()
    assert microphone.played(5).size == 0


# ---------- Calls and Voice questions ----------


class SpeakersMicrophone:
    """A mic whose speakers played `playing` (a video saying `video_says` through the fake Whisper)."""

    def __init__(self, playing: float = 0.0) -> None:
        self.playing = playing

    def played(self, seconds: float) -> np.ndarray:
        return np.full(int(seconds * SAMPLE_RATE), self.playing, dtype=np.float32)

    def close(self) -> None:
        pass


class TwoTextWhisper:
    """Writes `heard` for the mic's sound and `video` for the speakers' sound."""

    def __init__(self, heard: str, video: str = "") -> None:
        self.heard, self.video = heard, video

    def load(self) -> None:
        pass

    def transcribe(self, audio: np.ndarray) -> str:
        return self.video if float(np.max(audio)) == pytest.approx(0.05) else self.heard


class OneTurn:
    def __init__(self, audio: np.ndarray) -> None:
        self.audio = audio

    def record_until_silence(self, stop_event: threading.Event, playback: object = None,
                             on_barge_in: object = None) -> np.ndarray:
        return self.audio


def events_of(session: VoiceSession) -> list[tuple[str, str]]:
    session._listen_worker()
    found = []
    while not session.events.empty():
        found.append(session.events.get())
    return [event for event in found if event[0] != "status"]


@pytest.mark.parametrize(("who", "heard", "video", "playing", "expected"), [
    (ME, "open youtube", "", 0.0, [("heard", "open youtube")]),
    (SOMEONE, "open youtube and play my song", "", 0.0, [("someone", "open youtube and play my song")]),
    (SOMEONE, "Kairo stop", "", 0.0, [("someone", "Kairo stop")]),
    (SOMEONE, "Kairo stop", "he shouted kairo stop", 0.05, [("nothing", "")]),
    (SOMEONE, "Kairo stop", "subscribe to my channel", 0.05, [("someone", "Kairo stop")]),
    (SPEAKER_VOICE, "no", "no no no", 0.05, [("nothing", "")]),
])
def test_who_said_it(lock: VoiceLock, temporary_activity_log: Path, who: float, heard: str, video: str,
                     playing: float, expected: list) -> None:
    """VL-08: my voice asks; another person is "someone" (who may only stop or cancel); the video is nothing.
    The log says which, never the words."""
    session = VoiceSession(OneTurn(said(who)), TwoTextWhisper(heard, video), speaker=object(),
                           microphone=SpeakersMicrophone(playing), voice_lock=lock)
    assert events_of(session) == expected
    log = temporary_activity_log.read_text(encoding="utf-8") if temporary_activity_log.exists() else ""
    assert heard not in log


def test_no_voiceprint_every_voice_asks_as_before(tmp_path: Path) -> None:
    """VL-09"""
    session = VoiceSession(OneTurn(said(SOMEONE)), TwoTextWhisper("open youtube"), speaker=object(),
                           microphone=SpeakersMicrophone(), voice_lock=VoiceLock(FakeExtractor(), tmp_path / "none.npy"))
    assert events_of(session) == [("heard", "open youtube")]


def test_a_broken_lock_never_lets_a_voice_through(lock: VoiceLock) -> None:
    """VL-10: the model is missing: a clear error, and the sentence is not asked."""
    def broken(sound: np.ndarray) -> np.ndarray:
        raise VoiceLockError("The voice lock's model is not downloaded yet")

    lock.embedding = broken  # type: ignore[method-assign]
    session = VoiceSession(OneTurn(said(ME)), TwoTextWhisper("open youtube"), speaker=object(),
                           microphone=SpeakersMicrophone(), voice_lock=lock)
    found = events_of(session)
    assert found[0][0] == "error" and "not downloaded" in found[0][1]
    assert found[-1] == ("nothing", "")


def test_live_words_of_another_voice_are_never_shown(lock: VoiceLock) -> None:
    """VL-11: so a video's "no" can never cancel a send before the sentence is checked."""
    class Quick(TwoTextWhisper):
        def quick(self, audio: np.ndarray) -> str:
            return "no"

    for who, shown in ((SOMEONE, []), (ME, [("partial", "no")])):
        session = VoiceSession(OneTurn(said(who)), Quick("no"), speaker=object(), microphone=SpeakersMicrophone(),
                               voice_lock=lock)
        session._live_words(said(who))
        time.sleep(0.2)
        found = []
        while not session.events.empty():
            found.append(session.events.get())
        assert found == shown


# ---------- "Wake up Kairo" and "Kairo stop" ----------


class WakeMicWithSpeakers(WakeMicrophone):
    def __init__(self, script: list[np.ndarray], playing: float = 0.0) -> None:
        super().__init__(script)
        self.playing = playing

    def played(self, seconds: float) -> np.ndarray:
        return np.full(int(seconds * SAMPLE_RATE), self.playing, dtype=np.float32)


def voiced(seconds: float, who: float) -> list[np.ndarray]:
    """Wake's fake gate hears pieces above 0.5 as voice: my voice is 1.0 + who/10 (still "voice")."""
    return sound(seconds, 1.0 + who / 10)


class VoiceOf(FakeExtractor):
    """For the wake tests: the voice is in the loudest number again, as (value - 1) * 10."""

    def compute(self, stream: FakeStream) -> list[float]:
        self.calls += 1
        return VOICES[round((float(np.max(stream.sound)) - 1.0) * 10, 2)]


@pytest.fixture
def wake_lock(tmp_path: Path) -> VoiceLock:
    lock_now = VoiceLock(VoiceOf(), tmp_path / "voiceprint.npy")
    lock_now.enroll([said(1.0 + ME / 10), said(1.0 + ME / 10), said(1.0 + ME / 10)])
    return lock_now


def test_only_my_voice_wakes_kairo(wake_lock: VoiceLock, temporary_activity_log: Path) -> None:
    """VL-12: another voice says "Wake up Kairo": nothing (logged as "not your voice", never the words); then me."""
    microphone = WakeMicWithSpeakers(voiced(1, SOMEONE) + sound(1, 0.0) + voiced(1, ME) + sound(1, 0.0))
    woke: list[np.ndarray] = []
    kairo = listener(microphone, FakeWhisper("Wake up Kairo, open YouTube", "Wake up Kairo"), woke, voice_lock=wake_lock)
    kairo.start()
    wait_for(lambda: len(woke) == 1)
    kairo.close()
    log = temporary_activity_log.read_text(encoding="utf-8")
    assert '"why": "not your voice"' in log and "YouTube" not in log


@pytest.mark.parametrize(("who", "playing", "video", "stops"), [
    (SOMEONE, 0.0, "", True),                       # a friend in the room
    (SOMEONE, 0.05, "and kairo stop he said", False),  # the video on the speakers
    (SOMEONE, 0.05, "subscribe to my channel", True),  # a friend, while the video says something else
    (ME, 0.05, "and kairo stop he said", True),       # me, while the video plays
])
def test_kairo_stop_from_anyone_in_the_room_but_not_the_speakers(wake_lock: VoiceLock, who: float, playing: float,
                                                                 video: str, stops: bool) -> None:
    """VL-13"""
    microphone = WakeMicWithSpeakers(voiced(1, who) + sound(1, 0.0), playing)

    class Whisper(FakeWhisper):
        def transcribe(self, audio: np.ndarray) -> str:
            return video if float(np.max(audio)) == pytest.approx(0.05) else "Kairo, stop!"

    kairo = listener(microphone, Whisper(), voice_lock=wake_lock)
    kairo.start()
    if stops:
        wait_for(killswitch.is_stopped)
    else:
        time.sleep(0.6)
    kairo.close()
    assert killswitch.is_stopped() is stops


# ---------- The Hinglish model (D-66) ----------


def test_the_hinglish_model_comes_first_when_it_is_here(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """VL-14: HEAR_MODEL "hinglish" is tried first, then large-v3-turbo; it never guesses the language."""
    tried: list[str] = []
    monkeypatch.setattr(voice, "_cached_model", lambda name: tried.append(name) or "")
    with pytest.raises(voice.VoiceError):
        Transcriber().load()
    assert tried == ["hinglish", "large-v3-turbo", "small.en"]
    transcriber = Transcriber()
    transcriber.model_name = "hinglish"
    assert not transcriber.multilingual and transcriber.language_token == voice.HINGLISH_LANGUAGE
    assert voice._cached_model("hinglish") == ""  # nothing converted in the test's data folder


def test_the_hinglish_model_writes_without_the_english_hint() -> None:
    """VL-14: "en" (English letters), and no VOCABULARY_HINT (it looped with it); large-v3-turbo keeps the hint."""
    asked: list[dict] = []

    class Model:
        model = None

        def transcribe(self, audio: np.ndarray, language: str = "", multilingual: bool = False, **options: object):
            asked.append({"language": language, "multilingual": multilingual, **options})
            return iter([]), type("Info", (), {"language": language})()

    for name in ("hinglish", "large-v3-turbo"):
        transcriber = Transcriber()
        transcriber._model, transcriber.model_name, transcriber.device = Model(), name, "GPU"
        transcriber.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32))
    assert (asked[0]["language"], asked[0]["multilingual"], asked[0]["initial_prompt"]) == ("en", False, None)
    assert asked[1]["multilingual"] is True and asked[1]["initial_prompt"] == voice.VOCABULARY_HINT


def test_the_voice_lock_can_be_turned_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """VL-15: VOICE_LOCK = False in config.py: no lock at all."""
    import config

    monkeypatch.setattr(config, "VOICE_LOCK", False)
    assert voice.default_voice_lock() is None
    monkeypatch.setattr(config, "VOICE_LOCK", True)
    assert isinstance(voice.default_voice_lock(), VoiceLock)


def test_the_gate_still_hears_my_voice_values() -> None:
    """The wake tests' voices (1.01, 1.02...) are still "voice" for the fake gate."""
    assert FakeGate().is_speech(voiced(0.1, SOMEONE)[0])
