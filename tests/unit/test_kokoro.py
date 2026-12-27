"""Tests for Kairo's natural voice and how the Speaker uses it (D-68): NV-11 to NV-16 in TEST_CASES.md.

No real model: conftest.py says it is not downloaded and refuses to open it (NV-14). These tests pass fakes.
"""

import json
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from agent.brain import SPOKEN_STYLE
from interfaces import kokoro, voice
from interfaces.kokoro import (
    FILES,
    REPO,
    REVISION,
    VOICES,
    KokoroError,
    KokoroVoice,
    natural_voice,
    read_symbols,
    read_words,
)
from interfaces.kokoro import (
    model_files as real_model_files,  # taken before conftest.py swaps it out
)
from interfaces.pronounce import Pronouncer
from interfaces.voice import Speaker, VoiceSession


def log_lines(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def soon(check: Callable[[], bool]) -> None:
    for _ in range(300):
        if check():
            return
        threading.Event().wait(0.01)
    raise AssertionError("timed out")


class FakeNatural:
    """A natural voice: "|" cuts the text into pieces; each piece's sound is its number."""

    def __init__(self, fail_load: bool = False, fail_piece: str = "") -> None:
        self.made: list[str] = []
        self.loads = 0
        self.fail_load = fail_load
        self.fail_piece = fail_piece

    def load(self) -> None:
        self.loads += 1
        if self.fail_load:
            raise RuntimeError("the model file is broken")

    def pieces(self, text: str) -> list[str]:
        self.load()
        return text.split("|")

    def sound(self, piece: str) -> tuple[np.ndarray, int]:
        if piece == self.fail_piece:
            raise RuntimeError("onnx failed")
        self.made.append(piece)
        return np.full(4, len(self.made), dtype=np.float32), 24000


def speaker_with(natural: Any, play: Callable[[str, threading.Event], None] | None = None,
                 ) -> tuple[Speaker, list[str]]:
    """A real Speaker with a fake natural voice; playing records the piece's name."""
    speaker, played = Speaker(voice=natural), []

    def fake_play(audio: np.ndarray, rate: int, stopped: threading.Event) -> None:
        name = natural.made[int(audio[0]) - 1]
        played.append(name)
        if play:
            play(name, stopped)

    speaker._play = fake_play  # type: ignore[method-assign]
    return speaker, played


# ---------- NV-11 spoken in order, the next one made ahead ----------


def test_the_next_piece_is_made_while_one_plays() -> None:
    """NV-11: piece 2 is ready before piece 1 finishes playing; all three play in order."""
    natural = FakeNatural()

    def play(name: str, stopped: threading.Event) -> None:
        if name == "one":
            soon(lambda: "two" in natural.made)  # made while "one" is still playing

    speaker, played = speaker_with(natural, play)
    speaker.speak("one|two|three")
    assert played == ["one", "two", "three"]


def test_stop_during_a_piece_plays_nothing_more() -> None:
    """NV-11: talking over Kairo (stop) during piece 1: pieces 2 and 3 are never played."""
    natural = FakeNatural()
    speaker: Speaker

    def play(name: str, stopped: threading.Event) -> None:
        speaker.stop()

    speaker, played = speaker_with(natural, play)
    speaker.speak("one|two|three")
    assert played == ["one"]


def test_the_queue_still_keeps_order_across_answers() -> None:
    """Two things said one after the other keep their order, piece by piece (D-43 still holds)."""
    natural = FakeNatural()
    speaker, played = speaker_with(natural)
    first = threading.Thread(target=speaker.speak, args=("a1|a2",))
    first.start()
    first.join(timeout=5)
    speaker.speak("b1|b2")
    assert played == ["a1", "a2", "b1", "b2"]


# ---------- SV-09 sentences said as they come (D-69) ----------


def test_an_utterance_is_said_as_its_sentences_arrive() -> None:
    """SV-09: sentence 1 plays before sentence 2 even exists; sentence 3 is made while 2 plays; in order."""
    natural = FakeNatural()
    utterance = voice.Utterance()
    arrived = threading.Event()

    def play(name: str, stopped: threading.Event) -> None:
        if name == "one":
            utterance.add("two")  # Claude writes sentence 2 while sentence 1 is heard
            utterance.add("three")
        if name == "two":
            soon(lambda: "three" in natural.made)
            utterance.end()
        arrived.set()

    speaker, played = speaker_with(natural, play)
    utterance.add("one")
    speaker.speak(utterance)
    assert played == ["one", "two", "three"] and arrived.is_set()


def test_stop_ends_an_utterance_at_once() -> None:
    """SV-09: talking over Kairo during sentence 1: nothing more, even though end() never came."""
    natural = FakeNatural()
    utterance = voice.Utterance()
    speaker: Speaker

    def play(name: str, stopped: threading.Event) -> None:
        utterance.add("two")
        speaker.stop()

    speaker, played = speaker_with(natural, play)
    utterance.add("one")
    done = threading.Thread(target=speaker.speak, args=(utterance,))
    done.start()
    done.join(timeout=5)
    assert not done.is_alive() and played == ["one"]


def test_an_utterance_that_never_ends_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    """SV-09: a brain that died mid-answer: after the wait limit the voice moves on to what comes next."""
    monkeypatch.setattr(voice, "UTTERANCE_WAIT_SECONDS", 0.3)
    natural = FakeNatural()
    speaker, played = speaker_with(natural)
    utterance = voice.Utterance()
    utterance.add("one")
    speaker.speak(utterance)  # returns after about 0.3 s of nothing new
    speaker.speak("next")
    assert played == ["one", "next"]


def test_streamed_sentences_count_as_kairos_own_words() -> None:
    """SV-12: the session remembers each streamed sentence for the echo check, and answered() says nothing."""
    class Mute:
        def speak(self, text: Any, filler: bool = False) -> None:
            for _ in text.texts(threading.Event(), wait_seconds=0.1) if isinstance(text, voice.Utterance) else []:
                pass

    session = VoiceSession(recorder=SimpleNamespace(), transcriber=SimpleNamespace(), speaker=Mute(),
                           microphone=SimpleNamespace(), voice_lock=False)
    utterance = session.say_stream()
    utterance.add("Your battery is at eighty percent.")
    utterance.add("It is charging now.")
    utterance.end()
    session.answered("Your battery is at eighty percent. It is charging now.")
    assert voice.is_echo("your battery is at eighty percent it is charging", session.last_spoken)
    assert session._said_while_thinking == ""


# ---------- NV-12 fallback ----------


def test_without_the_model_windows_voice_says_the_whole_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """NV-12: not downloaded (as in every test): Windows' voice, the whole text at once, as before D-68."""
    speaker = Speaker()
    said: list[str] = []
    monkeypatch.setattr(speaker, "_windows_voice", lambda text: (said.append(text), (np.zeros(0), 0))[1])
    speaker.speak("Done. Your battery is full.")
    assert said == ["Done. Your battery is full."]


def test_which_voice_config_picks(temporary_activity_log: Path) -> None:
    """NV-12: "windows" = Windows' voice; a Kokoro voice that is not downloaded = Windows' voice, said in the log;
    an unknown name = a clear error."""
    assert natural_voice("windows") is None
    assert natural_voice("af_heart") is None
    assert log_lines(temporary_activity_log)[-1]["natural_voice"] == "missing"
    with pytest.raises(KokoroError, match="af_heart"):
        natural_voice("af_hart")
    with pytest.raises(KokoroError):
        KokoroVoice("nobody")


def test_config_names_a_real_voice() -> None:
    from config import VOICE

    assert VOICE == "windows" or VOICE in VOICES
    assert VOICES["af_heart"] == 3  # the number inside the model, from its own list


def test_a_voice_that_fails_to_load_gives_way_to_windows(monkeypatch: pytest.MonkeyPatch,
                                                         temporary_activity_log: Path) -> None:
    """NV-12: a broken model file: this answer and the next ones use Windows' voice; the log says why."""
    speaker = Speaker(voice=FakeNatural(fail_load=True))
    said: list[str] = []
    monkeypatch.setattr(speaker, "_windows_voice", lambda text: (said.append(text), (np.zeros(0), 0))[1])
    speaker.speak("Done.")
    speaker.speak("Again.")
    assert said == ["Done.", "Again."]
    assert log_lines(temporary_activity_log)[0]["natural_voice"] == "failed"


def test_a_piece_that_fails_is_skipped_not_read_by_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """A piece is Kokoro's symbols, not text: if it fails it is skipped, never read out by Windows' voice."""
    natural = FakeNatural(fail_piece="two")
    speaker, played = speaker_with(natural)
    monkeypatch.setattr(speaker, "_windows_voice", lambda text: pytest.fail("Windows read Kokoro's symbols"))
    speaker.speak("one|two|three")
    assert played == ["one", "three"]


# ---------- NV-13 loaded early, once ----------


def test_a_call_loads_the_voice_with_whisper() -> None:
    """NV-13: the call's preparation loads Kokoro too, so the first answer is not 3 s late."""
    natural = FakeNatural()
    transcriber = SimpleNamespace(load=lambda: None)
    session = VoiceSession(recorder=SimpleNamespace(), transcriber=transcriber, speaker=Speaker(voice=natural),
                           microphone=SimpleNamespace(close=lambda: None), voice_lock=SimpleNamespace())
    session._prepare_worker()
    assert natural.loads == 1
    assert session.events.get_nowait() == ("status", "loading")
    assert session.events.get_nowait() == ("status", "ready")


class FakeEngine:
    """sherpa-onnx's OfflineTts: remembers what it was asked."""

    def __init__(self) -> None:
        self.asked: list[Any] = []

    def generate(self, text: str, config: Any) -> SimpleNamespace:
        self.asked.append((text, config.sid, config.speed, config.tokens))
        return SimpleNamespace(samples=[0.0, 0.5, -0.5], sample_rate=24000)


@pytest.fixture
def model_folder(tmp_path: Path) -> dict[str, str]:
    """Tiny copies of the model's text files (the model itself is never opened in tests)."""
    (tmp_path / "tokens.txt").write_text("; 1\n  16\nˈ 156\nO 31\nd 46\nʌ 138\nn 56\n. 4\n", encoding="utf-8")
    (tmp_path / "lexicon-us-en.txt").write_text("done d ˈ ʌ n\ndone x\n", encoding="utf-8")
    return {name: str(tmp_path / name) for name in FILES}


def test_the_voice_loads_once_even_when_asked_twice(monkeypatch: pytest.MonkeyPatch,
                                                    model_folder: dict[str, str]) -> None:
    """NV-13: the call's preparation and the first answer may both ask: the model loads once, and a short warm-up
    sound is made (never played)."""
    opened: list[tuple[dict[str, str], str]] = []
    engine = FakeEngine()

    def open_engine(files: dict[str, str], device: str) -> FakeEngine:
        opened.append((files, device))
        threading.Event().wait(0.1)  # loading takes a moment: the second caller must wait, not load again
        return engine

    monkeypatch.setattr(kokoro, "_open_engine", open_engine)
    monkeypatch.setattr(kokoro, "provider", lambda: "cuda")
    monkeypatch.setattr(kokoro, "Espeak", lambda: lambda word, language="en-us": None)
    kairo = KokoroVoice("af_heart", model_folder)
    callers = [threading.Thread(target=kairo.load) for _ in range(2)]
    for caller in callers:
        caller.start()
    for caller in callers:
        caller.join(timeout=5)
    assert opened == [(model_folder, "cuda")] and kairo.device == "cuda"
    assert engine.asked == [("", 3, 1.0, [["ˈ", "O", "."]])]  # the warm-up, as af_heart (number 3)


def test_the_gpu_is_used_only_when_everything_it_needs_is_there(monkeypatch: pytest.MonkeyPatch) -> None:
    """NV-13: an NVIDIA GPU and every NVIDIA file that loads: "cuda". No GPU, or a missing file: "cpu"."""
    import ctranslate2

    loaded: list[str] = []
    monkeypatch.setattr(voice, "use_nvidia_runtime", list)
    monkeypatch.setattr(kokoro.ctypes, "WinDLL", lambda name: loaded.append(name))
    monkeypatch.setattr(ctranslate2, "get_cuda_device_count", lambda: 1)
    assert kokoro.provider() == "cuda"
    assert loaded == list(kokoro.CUDA_FILES)

    def missing(name: str) -> None:
        raise OSError(f"{name} not found")

    monkeypatch.setattr(kokoro.ctypes, "WinDLL", missing)
    assert kokoro.provider() == "cpu"
    monkeypatch.setattr(kokoro.ctypes, "WinDLL", lambda name: None)
    monkeypatch.setattr(ctranslate2, "get_cuda_device_count", lambda: 0)
    assert kokoro.provider() == "cpu"


def test_a_piece_becomes_sound(monkeypatch: pytest.MonkeyPatch, model_folder: dict[str, str]) -> None:
    """The symbols go to Kokoro one by one, unknown ones left out; the sound comes back as numbers."""
    engine = FakeEngine()
    kairo = KokoroVoice("af_heart", model_folder, engine=engine, pronouncer=Pronouncer({"done": "dˈʌn"}),
                        symbols=read_symbols(model_folder["tokens.txt"]))
    assert kairo.pieces("Done.") == ["dˈʌn."]
    audio, rate = kairo.sound("dˈʌn✓.")
    assert engine.asked == [("", 3, 1.0, [["d", "ˈ", "ʌ", "n", "."]])]
    assert rate == 24000 and audio.dtype == np.float32 and list(audio) == [0.0, 0.5, -0.5]


def test_without_files_the_voice_says_how_to_get_them() -> None:
    with pytest.raises(KokoroError, match="--download"):
        KokoroVoice("af_heart").load()


def test_the_word_list_and_symbols_are_read(model_folder: dict[str, str]) -> None:
    assert read_words(model_folder["lexicon-us-en.txt"]) == {"done": "dˈʌn"}  # the first line for a word wins
    symbols = read_symbols(model_folder["tokens.txt"])
    assert " " in symbols and "ˈ" in symbols and ";" in symbols


# ---------- NV-14 tests never load the real voice ----------


def test_tests_never_load_the_real_voice() -> None:
    """NV-14: conftest.py says the model is missing, and opening it fails loudly."""
    assert kokoro.model_files() is None
    with pytest.raises(AssertionError, match="real voice model"):
        kokoro._open_engine({}, "cpu")


# ---------- NV-15 same mix as me ----------


def test_kairo_answers_in_my_own_mix() -> None:
    """NV-15: the spoken style asks for the user's own mix, Hinglish in English letters."""
    assert "own mix" in SPOKEN_STYLE
    assert "English letters" in SPOKEN_STYLE and "never in Devanagari" in SPOKEN_STYLE
    assert "answer in English" not in SPOKEN_STYLE


# ---------- NV-16 download ----------


def test_download_fetches_the_four_files_at_the_pinned_version() -> None:
    """NV-16: --download asks Hugging Face for each file at the exact version; without download, only the cache."""
    asked: list[tuple[str, str, str, bool]] = []

    def fetch(repo: str, name: str, revision: str, local_files_only: bool) -> str:
        asked.append((repo, name, revision, local_files_only))
        return f"C:/cache/{name}"

    files = real_model_files(download=True, fetch=fetch)
    assert files == {name: f"C:/cache/{name}" for name in FILES}
    assert asked == [(REPO, name, REVISION, False) for name in FILES]
    real_model_files(fetch=fetch)
    assert asked[-1][3] is True  # a normal start never downloads


def test_a_missing_file_means_no_natural_voice_but_a_failed_download_says_so() -> None:
    def missing(*arguments: object, **options: object) -> str:
        raise FileNotFoundError("not in the cache")

    assert real_model_files(fetch=missing) is None
    with pytest.raises(FileNotFoundError):
        real_model_files(download=True, fetch=missing)


def test_the_voice_module_is_used_by_the_speaker() -> None:
    """The Speaker decides its voice through kokoro.natural_voice (here: not downloaded, so Windows')."""
    assert Speaker()._natural() is None
    assert voice.Speaker(voice=FakeNatural())._natural() is not None
