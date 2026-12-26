"""Unit tests for interfaces/voice.py. Cases V-07 to V-14, V-19 to V-30, V-33 to V-43 and WB-13 in
docs/TEST_CASES.md.

No microphone, no speaker and no Whisper model are used: only fakes and numbers (and the real
WebRTC echo canceller, which needs no sound card).
"""

import io
import json
import subprocess
import sys
import threading
import types
import wave
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Self

import numpy as np
import pytest

from interfaces import voice
from interfaces.voice import (
    CHUNK_SAMPLES,
    MODEL_MISSING,
    Microphone,
    Playback,
    Recorder,
    Speaker,
    SpeechDetector,
    Transcriber,
    VoiceError,
    VoiceSession,
    clean_transcript,
    is_echo,
    is_stop_phrase,
    loudness_per_chunk,
    read_wav,
    rms,
    speakable,
)

LOUD, QUIET = 0.2, 0.001


def feed(detector: SpeechDetector, level: float, seconds: float) -> str:
    """Feed the same loudness for some seconds; return the last state."""
    state = ""
    for _ in range(round(seconds / voice.CHUNK_SECONDS)):
        state = detector.feed(level)
    return state


# ---------- Hearing when you start and stop talking ----------


def test_loudness() -> None:
    assert rms(np.zeros(1600, dtype=np.float32)) == 0.0
    assert rms(np.ones(1600, dtype=np.float32)) == pytest.approx(1.0)


def test_stops_after_you_pause() -> None:
    """V-07: speech, then 1.2 s of quiet = done."""
    detector = SpeechDetector(threshold=0.05)
    assert feed(detector, QUIET, 0.5) == "waiting"
    assert feed(detector, LOUD, 1.0) == "speaking"
    assert feed(detector, QUIET, 0.6) == "speaking"  # a short pause between words is fine
    assert feed(detector, QUIET, 0.6) == "done"


def test_gives_up_if_you_say_nothing() -> None:
    """V-08"""
    assert feed(SpeechDetector(threshold=0.05), QUIET, 8.0) == "nothing"


def test_a_click_is_not_speech() -> None:
    """V-09: a 0.1 s sound (a click, a cough) does not count."""
    detector = SpeechDetector(threshold=0.05)
    detector.feed(LOUD)
    assert feed(detector, QUIET, 2.0) == "waiting"
    assert detector.heard_speech is False


def test_stops_at_the_time_limit() -> None:
    assert feed(SpeechDetector(threshold=0.05), LOUD, voice.MAX_RECORD_SECONDS) == "done"


def test_short_gaps_between_syllables_still_count_as_speech() -> None:
    """V-23: real speech is not loud in every 0.1 s piece. 3 loud pieces among the last 5 is enough.
    The old rule needed 3 IN A ROW, which is one reason talking over Kairo rarely worked."""
    detector = SpeechDetector(threshold=0.05)
    for level in (LOUD, QUIET, LOUD, QUIET, LOUD):
        detector.feed(level)
    assert detector.heard_speech


# ---------- Cleaning what Whisper heard ----------


def test_clean_transcript() -> None:
    """V-10: tidy spaces; drop the phantom words Whisper invents in silence."""
    assert clean_transcript("  Find   my resume. ") == "Find my resume."
    assert clean_transcript("Thank you.") == ""
    assert clean_transcript(" you ") == ""


def test_bye_is_never_thrown_away() -> None:
    """V-19: the bug where "bye" was in the phantom-word list, so a call could never end by voice."""
    assert clean_transcript("Bye.") == "Bye."
    assert is_stop_phrase(clean_transcript("Bye."))


@pytest.mark.parametrize("text", ["Stop.", "Bye, Kairo!", "that's all", "GOODBYE"])
def test_stop_phrases(text: str) -> None:
    """V-11"""
    assert is_stop_phrase(text)


def test_normal_questions_are_not_stop_phrases() -> None:
    assert not is_stop_phrase("stop the download and list my files")


def test_speakable_answers() -> None:
    """V-12: lists and paths are read naturally; long answers are cut."""
    assert speakable("Found:\n- a.pdf\n- b.pdf") == "Found: a.pdf b.pdf"
    assert speakable("It is in ~\\OneDrive\\Pictures") == "It is in your home folder, OneDrive Pictures"
    long_answer = "This is a sentence. " * 100
    spoken = speakable(long_answer)
    assert len(spoken) <= voice.MAX_SPOKEN_CHARACTERS + 40
    assert spoken.endswith("The rest is on your screen.")


# ---------- Speaking and the model ----------


def test_speaker_sends_text_through_stdin_not_the_command_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """V-13: an answer can never become part of a command (no command injection)."""
    seen: dict = {}

    class FakeProcess:
        returncode = 0

        def __init__(self, args: list[str], **kwargs: object) -> None:
            seen["args"] = args

        def communicate(self, data: bytes) -> tuple[bytes, None]:
            seen["stdin"] = data.decode("utf-8")
            return b"", None  # no sound: nothing is played

        def poll(self) -> int:
            return 0

    monkeypatch.setattr(voice.subprocess, "Popen", FakeProcess)
    Speaker().speak('Found it"; Remove-Item C:\\ -Recurse; "')
    assert "Remove-Item" in seen["stdin"]
    assert not any("Remove-Item" in part for part in seen["args"])
    assert "Microsoft Zira" in seen["args"][-1]  # the preferred voice is in the script (a fixed value)


def test_windows_voice_sound_is_read_into_numbers() -> None:
    """V-30: Kairo plays the sound itself, so it can measure how loud it is (16-bit WAV -> numbers)."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(22050)
        file.writeframes(np.array([0, 16384, -16384] * 735, dtype=np.int16).tobytes())  # 0.1 s
    audio, rate = read_wav(buffer.getvalue())
    assert rate == 22050
    assert audio.max() == pytest.approx(0.5) and audio.min() == pytest.approx(-0.5)
    assert loudness_per_chunk(audio, rate) == [pytest.approx(np.sqrt(1 / 6))]


def test_missing_model_gives_a_clear_message(monkeypatch: pytest.MonkeyPatch) -> None:
    """V-14: no silent download; a clear message says how to get the model."""
    import faster_whisper.utils

    def not_in_cache(*args: object, **kwargs: object) -> str:
        assert kwargs.get("local_files_only") is True
        raise FileNotFoundError("not cached")

    monkeypatch.setattr(faster_whisper.utils, "download_model", not_in_cache)
    with pytest.raises(VoiceError, match="not downloaded yet"):
        Transcriber().load()
    assert "--download" in MODEL_MISSING


# ---------- The recorder, fed fake audio ----------


def fake_audio(*parts: tuple[float, float]) -> Callable[[threading.Event], Iterator[np.ndarray]]:
    """Fake microphone: (loudness, seconds) parts, played as 0.1 s chunks."""
    def source(stop_event: threading.Event) -> Iterator[np.ndarray]:
        for level, seconds in parts:
            for _ in range(round(seconds / voice.CHUNK_SECONDS)):
                if stop_event.is_set():
                    return
                yield np.full(1600, level, dtype=np.float32)
    return source


def test_recorder_measures_the_room_then_records_speech() -> None:
    recorder = Recorder(fake_audio((0.002, 0.3), (0.1, 1.0), (0.002, 1.5)))
    audio = recorder.record_until_silence(threading.Event())
    assert audio is not None and len(audio) > 16000
    assert recorder.noise_floor == pytest.approx(0.002)
    assert recorder.level == 0.0  # back to 0 when not recording (the orb calms down)


class ScriptedPlayback:
    """Pretend Kairo is talking for the first `chunks` pieces of audio, at loudness `reference`."""

    def __init__(self, chunks: int, reference: float = 0.1) -> None:
        self.remaining = chunks
        self.reference = reference
        self.stopped = False

    def active(self) -> bool:  # the recorder asks this once per 0.1 s piece
        if self.remaining > 0 and not self.stopped:
            self.remaining -= 1
            return True
        return False

    def reference_level(self) -> float:
        return self.reference

    def stop(self) -> None:
        self.stopped = True


def test_talking_over_kairo_interrupts_it() -> None:
    """V-20: with earbuds (no echo), a normal voice over Kairo stops it. 0.08 is a quiet voice:
    the old fixed bar (0.06, 3 pieces in a row) often missed voices like this."""
    playback = ScriptedPlayback(chunks=40)
    recorder = Recorder(fake_audio((0.0, 1.0), (0.08, 1.0), (0.002, 1.5)))  # 1 s of Kairo alone, then you
    recorder.noise_floor = 0.002
    audio = recorder.record_until_silence(threading.Event(), playback, on_barge_in=playback.stop)
    assert playback.stopped
    assert audio is not None
    assert recorder.last_turn["interrupted"] is True


def test_kairos_own_echo_does_not_interrupt_it() -> None:
    """V-21: laptop speakers: the mic hears Kairo at 1/3 of its loudness. Kairo must not stop itself."""
    playback = ScriptedPlayback(chunks=30, reference=0.15)
    recorder = Recorder(fake_audio((0.05, 3.0)))
    recorder.noise_floor = 0.002
    interrupted: list[bool] = []
    audio = recorder.record_until_silence(threading.Event(), playback,
                                          on_barge_in=lambda: interrupted.append(True))
    assert interrupted == []
    assert audio is None  # all of it was Kairo: nothing for Whisper


def test_kairos_voice_is_never_sent_to_whisper() -> None:
    """V-24 (the bug found in my 5-minute call): Kairo talks for 2 s and the mic hears it (0.03),
    then I ask something. Only MY words may come back. Before the fix, the recording also held
    Kairo's whole answer, Whisper wrote it down, and Kairo answered its own words."""
    playback = ScriptedPlayback(chunks=20)
    recorder = Recorder(fake_audio((0.03, 2.0), (0.002, 0.5), (0.2, 1.0), (0.002, 1.5)))
    recorder.noise_floor = 0.002
    audio = recorder.record_until_silence(threading.Event(), playback)
    assert audio is not None
    assert not np.isclose(audio, 0.03).any()                    # none of Kairo's echo
    assert np.isclose(audio, 0.2).sum() == 10 * CHUNK_SAMPLES   # all of my words


def test_your_first_word_is_kept_when_you_interrupt() -> None:
    """V-25: Kairo notices you after ~0.3 s; the 0.5 s before is kept, so no word is cut."""
    playback = ScriptedPlayback(chunks=100)
    recorder = Recorder(fake_audio((0.0, 1.0), (0.2, 1.0), (0.002, 1.5)))
    recorder.noise_floor = 0.002
    audio = recorder.record_until_silence(threading.Event(), playback, on_barge_in=playback.stop)
    assert np.isclose(audio, 0.2).sum() == 10 * CHUNK_SAMPLES  # all 10 pieces of my words


def test_kairo_learns_how_loud_its_echo_is() -> None:
    """V-26: starts careful (assumes a strong echo), then measures the real one while it talks."""
    recorder = Recorder(fake_audio((0.05, 2.0)))
    assert recorder.echo_ratio == voice.START_ECHO_RATIO
    recorder.record_until_silence(threading.Event(), ScriptedPlayback(chunks=20, reference=0.1))
    assert recorder.echo_ratio == pytest.approx(0.5)  # the mic hears Kairo at half its loudness


def test_waiting_for_you_starts_after_kairo_finishes() -> None:
    """V-27: a 10 s answer is not "8 s of you saying nothing"."""
    playback = ScriptedPlayback(chunks=100)
    recorder = Recorder(fake_audio((0.0, 10.0), (0.002, 5.0), (0.2, 1.0), (0.002, 1.5)))
    recorder.noise_floor = 0.002
    assert recorder.record_until_silence(threading.Event(), playback) is not None


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_playback_knows_how_loud_kairo_was_just_now() -> None:
    """V-28: the echo reference is the loudest 0.1 s of the last 0.6 s. Kairo counts as talking
    until 0.5 s after the sound ends (its last words may still be on their way to the mic)."""
    clock = FakeClock()
    playback = Playback(clock)
    assert not playback.active() and playback.reference_level() == 0.0
    turn = playback.start([0.1, 0.5] + [0.1] * 8)
    clock.now += 0.35
    assert playback.active() and playback.reference_level() == 0.5
    clock.now += 0.6  # 0.95 s in: the loud piece (0.1 to 0.2 s) is now older than 0.6 s
    assert playback.reference_level() == 0.1
    playback.finish(turn)
    clock.now += 0.4
    assert playback.active()
    clock.now += 0.2
    assert not playback.active()


def test_an_old_sound_ending_never_ends_a_new_one() -> None:
    """V-28: "One moment." is stopped when the answer starts; its ending must not end the answer."""
    clock = FakeClock()
    playback = Playback(clock)
    filler = playback.start([0.1] * 10)
    playback.start([0.1] * 100)
    playback.finish(filler)
    clock.now += 5
    assert playback.active()


ANSWER = ("Your downloads has about 25 folders, like Datasend, Caradox, Locks, MyReactApp, "
          "System Design, and Telegram Desktop.")


def test_kairos_own_words_are_recognized_as_echo() -> None:
    """V-29: what Whisper wrote down in my real call, when the mic heard Kairo."""
    assert is_echo("Your downloads has about 25 folders, like Datasend, Caradox, Locks", ANSWER)


@pytest.mark.parametrize("heard", ["How many folders are in my downloads?", "What is inside MyReactApp?",
                                   "yes", "go on please"])
def test_real_replies_are_not_echo(heard: str) -> None:
    """V-29: a real question shares words with the answer, but not whole phrases."""
    assert not is_echo(heard, ANSWER)


# ---------- The microphone ----------


def test_open_mic_keeps_only_the_newest_sound() -> None:
    """While Kairo thinks, nobody reads the open mic: old pieces are dropped, never piled up."""
    microphone = Microphone()
    for number in range(voice.QUEUE_CHUNKS + 5):
        microphone._on_sound(np.full((CHUNK_SAMPLES, 1), number, dtype=np.float32), CHUNK_SAMPLES, None, None)
    assert microphone._pieces.get_nowait()[0] == 5  # the 5 oldest were dropped
    microphone.close()  # safe, even though no real stream was opened
    assert microphone._pieces.empty()


def test_a_muted_mic_is_never_reopened() -> None:
    """Mute or End sets the stop flag first; a listener that starts late must not turn the mic back on."""
    stop = threading.Event()
    stop.set()
    microphone = Microphone()
    microphone._open = lambda: pytest.fail("opened the mic after Mute")  # type: ignore[method-assign]
    assert list(microphone.chunks(stop)) == []


def test_a_dead_microphone_gives_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """An earbud running out of battery: no sound at all for 3 s is an error, not endless waiting."""
    monkeypatch.setattr(voice, "MIC_SILENT_SECONDS", 0.4)
    microphone = Microphone()
    monkeypatch.setattr(microphone, "_open", lambda: setattr(microphone, "_stream", "open"))
    with pytest.raises(VoiceError, match="stopped sending sound"):
        next(microphone.chunks(threading.Event()))


# ---------- A voice session with fake parts ----------


class FakeRecorder:
    def __init__(self, result: object) -> None:
        self.result = result
        self.on_barge_in: object = None

    def record_until_silence(self, stop_event: threading.Event, playback: object = None,
                             on_barge_in: object = None) -> object:
        self.on_barge_in = on_barge_in
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeMicrophone:
    def __init__(self) -> None:
        self.closes = 0

    def close(self) -> None:
        self.closes += 1


class FakeTranscriber:
    def __init__(self, text: str) -> None:
        self.text = text

    def load(self) -> None:
        pass

    def transcribe(self, audio: object) -> str:
        return self.text


def drain(session: VoiceSession) -> list[tuple[str, str]]:
    events = []
    while not session.events.empty():
        events.append(session.events.get())
    return events


def run_listen(recorder: object, transcriber: object) -> list[tuple[str, str]]:
    session = VoiceSession(recorder, transcriber, speaker=object(), microphone=FakeMicrophone())
    session._listen_worker()  # run the worker directly, without a thread
    return drain(session)


def test_session_hears_a_question() -> None:
    events = run_listen(FakeRecorder(np.ones(16000, dtype=np.float32)), FakeTranscriber(" find my resume "))
    assert events[-1] == ("heard", "find my resume")
    assert ("status", "listening") in events and ("status", "transcribing") in events


def test_session_reports_silence_and_phantom_words() -> None:
    assert run_listen(FakeRecorder(None), FakeTranscriber("x"))[-1] == ("nothing", "")
    assert run_listen(FakeRecorder(np.ones(16000)), FakeTranscriber("Thank you."))[-1] == ("nothing", "")


def test_session_reports_microphone_errors() -> None:
    events = run_listen(FakeRecorder(VoiceError("no microphone")), FakeTranscriber("x"))
    assert events[-1] == ("error", "no microphone")


def test_session_ignores_its_own_echo(temporary_activity_log: Path) -> None:
    """V-29: even if some echo slips through, Kairo's own words are never sent as a question.
    The log gets a "voice" line with numbers only (no audio, no words)."""
    session = VoiceSession(FakeRecorder(np.ones(16000)), FakeTranscriber(ANSWER), speaker=object(),
                           microphone=FakeMicrophone())
    session.last_spoken = ANSWER
    session._listen_worker(keep_mic_open=True)
    assert drain(session)[-1] == ("nothing", "")
    log_text = temporary_activity_log.read_text(encoding="utf-8")
    line = json.loads(log_text.splitlines()[-1])
    assert (line["event"], line["result"]) == ("voice", "echo")
    assert "Datasend" not in log_text


class FlakyRecorder:
    """A mic that stops sending sound `failures` times, then hears a question."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    def record_until_silence(self, stop_event: threading.Event, playback: object = None,
                             on_barge_in: object = None) -> object:
        self.calls += 1
        if self.calls <= self.failures:
            raise VoiceError("The microphone stopped sending sound. Is it still connected?")
        return np.ones(16000, dtype=np.float32)


@pytest.mark.parametrize(("failures", "in_a_call", "last_event", "reopened"), [
    (2, True, ("heard", "skip the song"), 2),   # a call opens the mic again and goes on
    (3, True, ("error", "The microphone stopped sending sound. Is it still connected?"), 2),  # then it says so
    (1, False, ("error", "The microphone stopped sending sound. Is it still connected?"), 0),  # Voice mode: at once
])
def test_a_call_opens_a_stopped_mic_again(monkeypatch: pytest.MonkeyPatch, temporary_activity_log: Path,
                                          failures: int, in_a_call: bool, last_event: tuple, reopened: int) -> None:
    """V-48: on 2026-12-02 Windows stopped the mic's sound 4 minutes into a call, and the call just ended."""
    monkeypatch.setattr(voice, "MIC_RETRY_SECONDS", 0.01)
    microphone = FakeMicrophone()
    session = VoiceSession(FlakyRecorder(failures), FakeTranscriber("skip the song"), speaker=object(),
                           microphone=microphone)
    session._listen_worker(keep_mic_open=in_a_call)
    assert drain(session)[-1] == last_event
    lines = [json.loads(line) for line in temporary_activity_log.read_text(encoding="utf-8").splitlines()
             if '"mic"' in line] if temporary_activity_log.exists() else []
    assert [line["mic"] for line in lines] == ["opened again"] * reopened


def hear(text: str, stop: bool = False) -> list[tuple[str, str]]:
    """A call started by "Wake up Kairo" (D-45): the session writes the sentence it was given."""
    from interfaces.wake import words_after_wake

    session = VoiceSession(FakeRecorder(None), FakeTranscriber(text), speaker=object(), microphone=FakeMicrophone())
    if stop:
        session.stop_event.set()
    session._hear_worker(np.ones(16000, dtype=np.float32), words_after_wake)
    return drain(session)


def test_a_wake_sentence_becomes_the_first_question() -> None:
    """WK-02: only the words after the phrase are the question; the phrase alone is "nothing" (the call listens)."""
    assert hear("Wake up Kairo, what's my battery?") == [("status", "transcribing"), ("heard", "what's my battery?")]
    assert hear("Wake up Kairo.")[-1] == ("nothing", "")
    assert hear("Wake up Kairo, open YouTube", stop=True) == [("status", "transcribing")]  # hung up meanwhile


def test_the_wake_word_can_choose_its_mic(fake_sound_card: None) -> None:
    """WK-11: the built-in mic is opened by its number; a call still opens Windows' default mic."""
    built_in = Microphone(echo_cancel=False, device=3)
    built_in._open()
    default = Microphone(echo_cancel=False)
    default._open()
    assert built_in._stream.options["device"] == 3 and default._stream.options["device"] is None


def test_voice_mode_turns_the_mic_off_after_one_question() -> None:
    """Voice mode closes the mic after each question; a call keeps it open (D-21)."""
    microphone = FakeMicrophone()
    session = VoiceSession(FakeRecorder(np.ones(16000)), FakeTranscriber("hi there"), speaker=object(),
                           microphone=microphone)
    session._listen_worker(keep_mic_open=False)
    assert microphone.closes == 1
    session._listen_worker(keep_mic_open=True)
    assert microphone.closes == 1


def test_call_speaks_and_listens_at_the_same_time() -> None:
    """V-22: in a call, Kairo speaks the answer while the mic already listens for your reply,
    and talking over it calls the speaker's stop()."""
    spoken: list[str] = []
    stops: list[bool] = []

    class FakeSpeaker:
        def speak(self, text: str, filler: bool = False) -> None:
            spoken.append(text)

        def stop(self) -> None:
            stops.append(True)

    recorder = FakeRecorder(np.ones(16000))
    session = VoiceSession(recorder, FakeTranscriber("and the PDFs?"), FakeSpeaker(), FakeMicrophone())
    session._speak_then_listen_worker("You have 4,113 screenshots.")
    events = drain(session)
    assert spoken == ["You have 4,113 screenshots."]
    assert events[0] == ("status", "speaking")
    assert events[-1] == ("heard", "and the PDFs?")
    recorder.on_barge_in()  # what the recorder does when you talk over Kairo
    assert stops == [True]


# ---------- The fast voice, stage 1: the ears (V-33 to V-38, D-43) ----------


class FakeVad:
    """Silero's answer, decided by the test: one speech probability per 32 ms window, from the audio itself
    (a "voice" is any sample above 0.15, so tests can make loud NON-speech too)."""

    def __call__(self, audio: np.ndarray) -> np.ndarray:
        windows = audio.reshape(-1, voice.VAD_WINDOW)
        return (windows.max(axis=1) > 0.15).astype(np.float32).reshape(-1, 1)


def piece(level: float) -> np.ndarray:
    return np.full(CHUNK_SAMPLES, level, dtype=np.float32)


def test_the_gate_judges_the_newest_piece() -> None:
    """V-33: Silero says speech for a voice, not for silence; it looks at the newest 0.1 s."""
    gate = voice.SpeechGate(FakeVad())
    assert gate.is_speech(piece(0.0)) is False
    assert gate.is_speech(piece(0.2)) is True
    assert gate.is_speech(piece(0.0)) is False  # the voice before is history now


def test_the_real_silero_model_hears_no_speech_in_silence_or_hum() -> None:
    """V-33: the real model inside faster-whisper (no download, runs on the CPU)."""
    gate = voice.SpeechGate()
    hum = 0.05 * np.sin(2 * np.pi * 120 * np.arange(CHUNK_SAMPLES * 20) / voice.SAMPLE_RATE)
    assert not any(gate.is_speech(hum[start:start + CHUNK_SAMPLES].astype(np.float32))
                   for start in range(0, len(hum), CHUNK_SAMPLES))
    assert not gate.is_speech(np.zeros(CHUNK_SAMPLES, dtype=np.float32))


def test_loud_music_is_never_taken_for_you() -> None:
    """V-34: loud for 3 seconds, but not a person (the gate says no): nothing is recorded."""
    recorder = Recorder(fake_audio((0.002, 0.3), (0.1, 3.0), (0.002, 6.0)), gate=voice.SpeechGate(FakeVad()))
    assert recorder.record_until_silence(threading.Event()) is None


def test_with_the_gate_a_turn_ends_after_0_8_seconds() -> None:
    """V-34: you speak for 1 s, then 0.8 s of quiet ends the turn (it was 1.2 s)."""
    chunks_read = []

    def counting(stop_event: threading.Event) -> Iterator[np.ndarray]:
        for chunk in fake_audio((0.002, 0.3), (0.3, 1.0), (0.002, 5.0))(stop_event):
            chunks_read.append(chunk)
            yield chunk

    audio = Recorder(counting, gate=voice.SpeechGate(FakeVad())).record_until_silence(threading.Event())
    assert audio is not None
    assert len(chunks_read) == 3 + 10 + 8  # calibration, speech, exactly 0.8 s of quiet


@pytest.mark.parametrize("text", [
    "Do you have bread? You have bread, too? Bread piece, bread piece, bread piece.",
    "Do you have a voice actor? I have a voice actor. Do you have a voice actor? I have a voice actor.",
])
def test_whisper_loops_are_thrown_away(text: str) -> None:
    """V-35: real lines from my call log (2026-11-30): a video or noise, not me."""
    assert clean_transcript(text) == ""


@pytest.mark.parametrize("text", ["Bye bye.", "Play Ishq, the Ishq song by Faheem Abdullah.",
                                  "Go back, go back to the first video."])
def test_real_questions_are_not_loops(text: str) -> None:
    """V-35: one word twice, or a phrase twice, is how people talk."""
    assert clean_transcript(text) == text


class Segment:
    def __init__(self, text: str, no_speech: float = 0.1, confidence: float = -0.3, compression: float = 1.5) -> None:
        self.text, self.no_speech_prob, self.avg_logprob, self.compression_ratio = text, no_speech, confidence, compression


def test_whisper_signs_of_invented_text() -> None:
    """V-35: "nobody spoke" (and unsure), or text that squeezes small (it repeats): dropped."""
    assert voice.is_trustworthy(Segment("Make the video full screen."))
    assert not voice.is_trustworthy(Segment("Thank you.", no_speech=0.9, confidence=-1.4))
    assert voice.is_trustworthy(Segment("Okay.", no_speech=0.9, confidence=-0.2))  # sure of the words: kept
    assert not voice.is_trustworthy(Segment("la la la la la la la", compression=3.1))


class FakeEngine:
    """Whisper's engine (ctranslate2): its language guess is decided by the test."""

    is_multilingual = True

    def __init__(self, guess: str) -> None:
        self.guess = guess

    def detect_language(self, encoder_output: object) -> list:
        return [[(f"<|{self.guess}|>", 0.9), ("<|en|>", 0.05)]]


class FakeWhisper:
    """faster-whisper's model: returns (segments, info). Like the real one, `multilingual=True` detects the
    language from the SAME encoder pass, while the segments are read, and info still says the language it was
    given. Its engine wears Kairo's real wrapper (_LanguageHeard). Records what it was asked."""

    def __init__(self, guess: str, segments: list[Segment]) -> None:
        self.segments, self.asked, self.encoder_passes, self.speechless = segments, [], 0, False
        self.model = voice._LanguageHeard(FakeEngine(guess))

    def transcribe(self, audio: np.ndarray, language: str | None = None, multilingual: bool = False,
                   **options: object) -> tuple:
        self.asked.append((language, multilingual))
        return self._segments(multilingual), type("Info", (), {"language": language})()

    def _segments(self, multilingual: bool) -> Iterator[Segment]:
        if self.speechless:  # nothing to write: no pass, no detection
            return
        self.encoder_passes += 1
        if multilingual:
            self.model.detect_language("the encoder output of this pass")
        yield from self.segments


def loaded(model: FakeWhisper, name: str) -> Transcriber:
    transcriber = Transcriber()
    transcriber._model, transcriber.model_name, transcriber.device = model, name, "GPU"
    return transcriber


HINDI = "मेरा बैटरी कितना है"  # "my battery, how much is it"


def test_hindi_and_english_are_both_heard_in_one_pass() -> None:
    """V-36: the multilingual model keeps Whisper's own guess when it is Hindi or English, found in the same
    encoder pass that writes the words (V-46: it ran twice before, 723 ms -> 459 ms in a call)."""
    model = FakeWhisper("hi", [Segment(HINDI)])
    transcriber = loaded(model, "large-v3-turbo")
    assert transcriber.transcribe(np.zeros(16000, np.float32)) == HINDI
    assert transcriber.language == "hi"
    assert model.asked == [("en", True)] and model.encoder_passes == 1


def test_a_wild_language_guess_is_read_again_as_english() -> None:
    """V-36: a cough guessed as Welsh is not Kairo's business: read again as English."""
    model = FakeWhisper("cy", [Segment("Open YouTube.")])
    transcriber = loaded(model, "large-v3-turbo")
    assert transcriber.transcribe(np.zeros(16000, np.float32)) == "Open YouTube."
    assert model.asked == [("en", True), ("en", False)] and transcriber.language == "en"


def test_a_language_is_never_left_over_from_the_sentence_before() -> None:
    """V-46: Hindi, then a sentence with nothing to write: that one is not reported as Hindi."""
    model = FakeWhisper("hi", [Segment(HINDI)])
    transcriber = loaded(model, "large-v3-turbo")
    transcriber.transcribe(np.zeros(16000, np.float32))
    model.speechless = True
    assert transcriber.transcribe(np.zeros(16000, np.float32)) == ""
    assert transcriber.language == "en"


def test_the_engine_wrapper_changes_nothing_else() -> None:
    """V-46: every other part of Whisper's engine is reached as before."""
    engine = voice._LanguageHeard(FakeEngine("hi"))
    assert engine.is_multilingual is True and engine.language == ""
    assert engine.detect_language(None)[0][0] == ("<|hi|>", 0.9) and engine.language == "hi"


def test_faster_whisper_still_detects_in_the_writing_pass() -> None:
    """V-46: the one-pass trick relies on faster-whisper's own `multilingual` option, which detects the language
    from the encoder output it writes with. If a new version changes that, this test says so."""
    import inspect

    from faster_whisper import WhisperModel

    assert "multilingual" in inspect.signature(WhisperModel.transcribe).parameters
    writing = inspect.getsource(WhisperModel.generate_segments)
    assert "if options.multilingual:" in writing and "self.model.detect_language(encoder_output)" in writing


def test_invented_pieces_are_left_out_of_the_text() -> None:
    """V-35"""
    model = FakeWhisper("en", [Segment("Make it full screen."), Segment("Thank you.", no_speech=0.95, confidence=-1.5)])
    assert loaded(model, "small.en").transcribe(np.zeros(16000, np.float32)) == "Make it full screen."
    assert model.asked == [("en", False)]  # an English-only model is never asked to guess


@pytest.fixture
def models(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Which models are downloaded, and whether the GPU works, decided by each test."""
    state: dict = {"cached": {"large-v3-turbo", "small.en"}, "gpu": True, "opened": []}
    monkeypatch.setattr(voice, "_cached_model", lambda name: f"/models/{name}" if name in state["cached"] else "")

    def gpu(path: str) -> object:
        state["opened"].append(("GPU", path))
        return object() if state["gpu"] else None

    def cpu(path: str) -> object:
        state["opened"].append(("CPU", path))
        return object()

    monkeypatch.setattr(voice, "_open_on_gpu", gpu)
    monkeypatch.setattr(voice, "_open_on_cpu", cpu)
    return state


def test_the_big_model_on_the_gpu_when_it_can(models: dict) -> None:
    """V-37"""
    transcriber = Transcriber()
    transcriber.load()
    assert (transcriber.model_name, transcriber.device, transcriber.multilingual) == ("large-v3-turbo", "GPU", True)


def test_no_gpu_means_the_small_model_on_the_cpu(models: dict) -> None:
    """V-37: the big model on a CPU would be too slow for a call."""
    models["gpu"] = False
    transcriber = Transcriber()
    transcriber.load()
    assert (transcriber.model_name, transcriber.device) == ("small.en", "CPU")
    assert models["opened"][-1] == ("CPU", "/models/small.en")


def test_without_the_big_model_the_small_one_still_uses_the_gpu(models: dict) -> None:
    """V-37: turbo not downloaded yet: small.en, on the GPU."""
    models["cached"] = {"small.en"}
    transcriber = Transcriber()
    transcriber.load()
    assert (transcriber.model_name, transcriber.device) == ("small.en", "GPU")


def test_a_hanging_gpu_never_hangs_the_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """V-38: today's bug: the GPU attempt hung for minutes. Now it gives up after GPU_START_SECONDS."""
    import ctranslate2
    import faster_whisper

    release = threading.Event()

    def hangs(*arguments: object, **options: object) -> None:
        release.wait(10)
        raise RuntimeError("never ready")

    monkeypatch.setattr(voice, "use_nvidia_runtime", list)
    monkeypatch.setattr(ctranslate2, "get_cuda_device_count", lambda: 1)
    monkeypatch.setattr(faster_whisper, "WhisperModel", hangs)
    monkeypatch.setattr(voice, "GPU_START_SECONDS", 0.2)
    try:
        assert voice._open_on_gpu("/models/large-v3-turbo") is None
    finally:
        release.set()


# ---------- Kairo never cuts itself off (WB-13, D-43 stage 3) ----------


@pytest.fixture
def pretend_voice(monkeypatch: pytest.MonkeyPatch) -> tuple[Speaker, list[str]]:
    """A real Speaker (its queue, its stop) with a pretend voice: each sentence "plays" 0.3 s unless stopped."""
    speaker, texts, played = Speaker(), [], []

    def synthesize(text: str) -> tuple[np.ndarray, int]:
        texts.append(text)
        return np.full(1, len(texts) - 1, dtype=np.float32), 1

    def play(audio: np.ndarray, rate: int, stopped: threading.Event) -> None:
        text = texts[int(audio[0])]
        played.append(f"start {text}")
        played.append(f"{'cut' if stopped.wait(0.3) else 'done'} {text}")

    monkeypatch.setattr(speaker, "_synthesize", synthesize)
    monkeypatch.setattr(speaker, "_play", play)
    return speaker, played


def say_in_background(speaker: Speaker, text: str, filler: bool = False) -> threading.Thread:
    talking = threading.Thread(target=speaker.speak, args=(text, filler))
    talking.start()
    return talking


def soon(check: Callable[[], bool]) -> None:
    for _ in range(200):
        if check():
            return
        threading.Event().wait(0.01)
    raise AssertionError("timed out")


def test_kairo_finishes_each_sentence_in_order(pretend_voice: tuple[Speaker, list[str]]) -> None:
    """WB-13: "Let me check..." is finished before the answer, and three sentences keep their order."""
    speaker, played = pretend_voice
    talking = [say_in_background(speaker, "Let me check.")]
    soon(lambda: played == ["start Let me check."])
    talking.append(say_in_background(speaker, "Found it."))
    soon(lambda: speaker._tickets == 2)
    talking.append(say_in_background(speaker, "It is full."))
    for thread in talking:
        thread.join(timeout=3)
    assert played == ["start Let me check.", "done Let me check.", "start Found it.", "done Found it.",
                      "start It is full.", "done It is full."]


def test_a_filler_gives_way_to_real_words(pretend_voice: tuple[Speaker, list[str]]) -> None:
    """WB-13: "One moment." is cut as soon as the answer is ready."""
    speaker, played = pretend_voice
    filler = say_in_background(speaker, "One moment.", filler=True)
    soon(lambda: played == ["start One moment."])
    answer = say_in_background(speaker, "It is full.")
    filler.join(timeout=3)
    answer.join(timeout=3)
    assert played == ["start One moment.", "cut One moment.", "start It is full.", "done It is full."]


def test_talking_over_kairo_stops_what_plays_and_what_waits(pretend_voice: tuple[Speaker, list[str]]) -> None:
    """WB-13: stop() (barge-in, hang-up, kill switch) ends the sentence playing AND the ones queued."""
    speaker, played = pretend_voice
    first = say_in_background(speaker, "Let me check.")
    soon(lambda: played == ["start Let me check."])
    waiting = say_in_background(speaker, "It is full.")
    soon(lambda: speaker._tickets == 2)
    speaker.stop()
    first.join(timeout=3)
    waiting.join(timeout=3)
    assert played == ["start Let me check.", "cut Let me check."]
    say_in_background(speaker, "Yes?").join(timeout=3)  # after a stop, Kairo can talk again
    assert played[-1] == "done Yes?"


def test_words_said_while_thinking_count_as_kairos_own_echo() -> None:
    """WB-13: the mic hearing "Let me check your battery." (said before the answer) is echo, not you."""
    class QuietSpeaker:
        def speak(self, text: str, filler: bool = False) -> None:
            pass

        def stop(self) -> None:
            pass

    session = VoiceSession(FakeRecorder(np.ones(16000)), FakeTranscriber("Let me check your battery."),
                           QuietSpeaker(), FakeMicrophone())
    session.say("Let me check your battery.")
    session.speak_then_listen("It is full, at 100 percent.")
    events: list[tuple[str, str]] = []
    soon(lambda: events.extend(drain(session)) or ("nothing", "") in events or any(kind == "heard" for kind, _ in events))
    assert ("nothing", "") in events and not any(kind == "heard" for kind, _ in events)


# ---------- Echo cancel against everything the laptop plays (V-39 to V-43, D-43 stage 2) ----------

FRAME = voice.ECHO_FRAME


def frame(value: float) -> np.ndarray:
    return np.full(FRAME, value, dtype=np.float32)


def firsts(sound: np.ndarray) -> list[float]:
    """The first sample of each 10 ms frame (the tests give each frame one value)."""
    return [round(float(sound[i * FRAME]), 3) for i in range(len(sound) // FRAME)]


class FakeLoopback:
    """The speakers heard from the inside: 10 ms of 0.5 at a time, in stereo. `fail_after` reads, it breaks."""

    def __init__(self, fail_after: int = 0) -> None:
        self.reads, self.fail_after = 0, fail_after

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *problem: object) -> None:
        pass

    def record(self, numframes: int) -> np.ndarray:
        self.reads += 1
        if self.fail_after and self.reads > self.fail_after:
            raise OSError("the speakers were unplugged")
        threading.Event().wait(0.01)
        return np.full((numframes, 2), 0.5, dtype=np.float32)


def test_nothing_played_is_silence() -> None:
    """V-39: no speaker sound yet = silence, exactly as long as the mic piece."""
    assert np.array_equal(voice.SpeakerSound().take(10), np.zeros(10 * FRAME, dtype=np.float32))


def test_the_speakers_sound_of_the_same_moment_is_used() -> None:
    """V-39: sound waiting longer than the piece + 20 ms is dropped (too late to help); too little: silence first."""
    speakers = voice.SpeakerSound()
    for number in range(1, 16):  # 150 ms waiting for a 100 ms piece
        speakers._push(frame(number))
    assert firsts(speakers.take(10)) == list(range(4, 14))  # 1 to 3 were too old; 14 and 15 wait
    speakers._push(frame(16))
    assert firsts(speakers.take(10)) == [0] * 7 + [14, 15, 16]
    speakers._push(np.stack([frame(0.2), frame(0.4)], axis=1))  # stereo: both channels mixed
    assert firsts(speakers.take(1)) == [0.3]


def test_the_speakers_are_heard_in_the_background() -> None:
    """V-39: once started, a thread keeps reading the loopback; close() ends it."""
    loopback = FakeLoopback()
    speakers = voice.SpeakerSound(open_loopback=lambda: loopback)
    speakers.start()
    soon(lambda: firsts(speakers.take(1)) == [0.5])
    speakers.close()
    reads = loopback.reads
    threading.Event().wait(0.1)
    assert loopback.reads <= reads + 1


def test_speakers_that_cannot_be_heard_say_so_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """V-43: no loopback (or it hangs): start() raises, so the mic goes on without echo cancel."""
    def no_loopback() -> FakeLoopback:
        raise OSError("no loopback on this sound card")

    with pytest.raises(OSError, match="no loopback"):
        voice.SpeakerSound(open_loopback=no_loopback).start()
    monkeypatch.setattr(voice, "LOOPBACK_START_SECONDS", 0.2)
    hanging = threading.Event()
    with pytest.raises(VoiceError, match="could not hear the speakers"):
        voice.SpeakerSound(open_loopback=lambda: hanging.wait(5) or FakeLoopback()).start()
    hanging.set()


def test_speakers_lost_in_a_call_become_silence(temporary_activity_log: Path) -> None:
    """V-43: earbuds unplugged mid-call: silence from then on, logged once, nothing crashes."""
    speakers = voice.SpeakerSound(open_loopback=lambda: FakeLoopback(fail_after=3))
    speakers.start()
    soon(lambda: '"speakers lost"' in (temporary_activity_log.read_text(encoding="utf-8")
                                        if temporary_activity_log.exists() else ""))
    speakers.take(50)  # what was heard before is old by now
    assert firsts(speakers.take(2)) == [0, 0]


def speechlike(seconds: float, seed: int, syllables: float, loudness: float) -> np.ndarray:
    """Noise shaped like talking: louder and softer a few times a second."""
    noise = np.convolve(np.random.default_rng(seed).standard_normal(int(voice.SAMPLE_RATE * seconds)),
                        np.hanning(9), "same")
    sound = noise * np.abs(np.sin(np.pi * syllables * np.arange(len(noise)) / voice.SAMPLE_RATE)) ** 2
    return (sound * loudness / np.sqrt(np.mean(sound ** 2))).astype(np.float32)


def a_room(you: bool) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """6 s of a video on the speakers; the mic hears it 48 ms late (as measured on 2026-12-01) at 0.02,
    plus room noise, plus (if `you`) a voice at 0.03 from 4 s to 6 s."""
    played = speechlike(6, 1, 3.0, 0.25)
    echo = np.convolve(np.concatenate([np.zeros(768, np.float32), played]), np.exp(-np.arange(400) / 60.0))
    echo = echo[:len(played)] * 0.02 / np.sqrt(np.mean(echo[voice.SAMPLE_RATE:len(played)] ** 2))
    mine = np.zeros_like(played)
    if you:
        mine[voice.SAMPLE_RATE * 4:] = speechlike(2, 3, 4.3, 0.03)
    room = np.random.default_rng(2).standard_normal(len(played)).astype(np.float32) * 0.002
    return played, (echo + room + mine).astype(np.float32), mine


def through_the_canceller(played: np.ndarray, heard: np.ndarray) -> np.ndarray:
    canceller = voice.EchoCanceller()  # the real WebRTC one
    return np.concatenate([canceller.clean(heard[start:start + CHUNK_SAMPLES], played[start:start + CHUNK_SAMPLES])
                           for start in range(0, len(heard), CHUNK_SAMPLES)])


def loudness(sound: np.ndarray) -> float:
    return float(np.sqrt(np.mean(sound ** 2)))


def test_echo_cancel_removes_what_the_laptop_plays() -> None:
    """V-40: after 2 s of learning, the video's echo is at least 15 dB quieter (22 dB when measured)."""
    played, heard, _ = a_room(you=False)
    cleaned = through_the_canceller(played, heard)
    later = slice(voice.SAMPLE_RATE * 2, None)
    assert 20 * np.log10(loudness(heard[later]) / loudness(cleaned[later])) >= 15


def test_your_voice_survives_echo_cancel() -> None:
    """V-41: talking while the video plays: most of your voice is kept (about 80% when measured),
    many times louder than what is left of the video."""
    played, heard, mine = a_room(you=True)
    yours = slice(voice.SAMPLE_RATE * 4, None)
    with_you = through_the_canceller(played, heard)[yours]
    without_you = through_the_canceller(*a_room(you=False)[:2])[yours]
    assert loudness(with_you) >= 0.6 * loudness(mine[yours])
    assert loudness(with_you) >= 5 * loudness(without_you)


class FakeCanceller:
    """Takes the speakers' sound away exactly, and remembers what it was given."""

    def __init__(self, error: Exception | None = None) -> None:
        self.given: list[np.ndarray] = []
        self.error = error

    def clean(self, heard: np.ndarray, played: np.ndarray) -> np.ndarray:
        if self.error:
            raise self.error
        self.given.append(played)
        return heard - played


def test_the_mic_cleans_every_piece() -> None:
    """V-42: the queue gets the cleaned piece, using the speakers' sound of that moment."""
    microphone = Microphone()
    speakers, canceller = voice.SpeakerSound(), FakeCanceller()
    microphone._speakers, microphone._canceller = speakers, canceller
    for _ in range(10):
        speakers._push(frame(0.1))
    microphone._on_sound(np.full((CHUNK_SAMPLES, 1), 0.3, dtype=np.float32), CHUNK_SAMPLES, None, None)
    piece = microphone._pieces.get_nowait()
    assert len(piece) == CHUNK_SAMPLES and np.allclose(piece, 0.2)
    assert len(canceller.given) == 1 and np.allclose(canceller.given[0], 0.1)
    assert microphone.echo_cancelling


def test_the_real_canceller_fits_the_mic() -> None:
    """V-42: the real WebRTC canceller takes a 0.1 s mic piece and gives back 0.1 s."""
    microphone = Microphone()
    microphone._speakers, microphone._canceller = voice.SpeakerSound(), voice.EchoCanceller()
    microphone._on_sound(np.zeros((CHUNK_SAMPLES, 1), dtype=np.float32), CHUNK_SAMPLES, None, None)
    assert microphone._pieces.get_nowait().shape == (CHUNK_SAMPLES,)


SPEAKERS_AFTER_SOUNDDEVICE = """
import sounddevice, soundcard  # sounddevice first: this thread's COM is then the kind soundcard cannot share
from interfaces.voice import SpeakerSound
try:
    soundcard.default_speaker()
except Exception:
    print("no speakers")
    raise SystemExit
speakers = SpeakerSound()
speakers.start()
speakers.close()
print("heard the speakers")
"""


def test_the_speakers_can_be_heard_whatever_loaded_first() -> None:
    """V-47: echo cancel failed with "Error 0x800401f0" when sounddevice was loaded before soundcard (COM was on
    only in the main thread, DEVLOG 2026-12-02). Each speakers' thread now switches COM on itself.
    Real speakers, in a fresh Python (the order of loading matters); nothing is kept."""
    done = subprocess.run([sys.executable, "-c", SPEAKERS_AFTER_SOUNDDEVICE], capture_output=True, text=True,
                          cwd=Path(voice.__file__).resolve().parent.parent, timeout=60,
                          check=False)  # the test reads the answer itself, below
    if done.stdout.strip() == "no speakers":
        pytest.skip("this PC has no speakers")
    assert done.stdout.strip() == "heard the speakers", done.stderr[-500:]


def test_a_canceller_that_fails_mid_call_never_stops_the_mic(temporary_activity_log: Path) -> None:
    """V-43: an error in the sound card's thread would end the mic: the raw piece goes on, logged once."""
    microphone = Microphone()
    microphone._speakers, microphone._canceller = voice.SpeakerSound(), FakeCanceller(RuntimeError("boom"))
    for _ in range(2):
        microphone._on_sound(np.full((CHUNK_SAMPLES, 1), 0.3, dtype=np.float32), CHUNK_SAMPLES, None, None)
    assert [float(piece[0]) for piece in (microphone._pieces.get_nowait(), microphone._pieces.get_nowait())] == \
        pytest.approx([0.3, 0.3])
    assert not microphone.echo_cancelling
    lines = [json.loads(line) for line in temporary_activity_log.read_text(encoding="utf-8").splitlines()]
    assert [(line["echo_cancel"], line["reason"]) for line in lines] == [("off", "RuntimeError: boom")]


class FakeInputStream:
    """sounddevice's InputStream, without a sound card."""

    def __init__(self, **options: object) -> None:
        self.options = options

    def start(self) -> None:
        pass

    def close(self) -> None:
        pass


@pytest.fixture
def fake_sound_card(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(InputStream=FakeInputStream,
                                                                          PortAudioError=OSError))


def test_the_mic_opens_with_echo_cancel(fake_sound_card: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """V-42: opening the mic also starts hearing the speakers; closing it stops both."""
    loopback = FakeLoopback()
    monkeypatch.setattr(voice, "_default_loopback", lambda: loopback)
    microphone = Microphone()
    microphone._open()
    assert microphone.is_open and microphone.echo_cancelling
    microphone.close()
    assert not microphone.is_open and not microphone.echo_cancelling


def mic_without_echo_cancel(log: Path) -> dict:
    """Open the mic; it must work raw. Returns the log line that says why echo cancel is off."""
    microphone = Microphone()
    microphone._open()
    assert microphone.is_open and not microphone.echo_cancelling
    microphone.close()
    return json.loads(log.read_text(encoding="utf-8").splitlines()[-1])


def test_without_a_loopback_the_mic_works_raw(fake_sound_card: None, monkeypatch: pytest.MonkeyPatch,
                                              temporary_activity_log: Path) -> None:
    """V-43: a sound card without loopback never stops a call: the raw mic, as before D-43, logged."""
    def no_loopback() -> FakeLoopback:
        raise OSError("no loopback on this sound card")

    monkeypatch.setattr(voice, "_default_loopback", no_loopback)
    line = mic_without_echo_cancel(temporary_activity_log)
    assert (line["echo_cancel"], line["reason"]) == ("off", "OSError: no loopback on this sound card")


def test_without_the_canceller_package_the_mic_works_raw(fake_sound_card: None, monkeypatch: pytest.MonkeyPatch,
                                                         temporary_activity_log: Path) -> None:
    """V-43: the same when LiveKit's package is missing (and the speakers are never even opened)."""
    def missing() -> object:
        raise ImportError("No module named 'livekit'")

    monkeypatch.setattr(voice, "_default_loopback", lambda: pytest.fail("the speakers were opened"))
    monkeypatch.setattr(voice, "_webrtc_processor", missing)
    line = mic_without_echo_cancel(temporary_activity_log)
    assert line["echo_cancel"] == "off" and "livekit" in line["reason"]


def test_tests_can_turn_echo_cancel_off(fake_sound_card: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voice, "_default_loopback", lambda: pytest.fail("the speakers were opened"))
    microphone = Microphone(echo_cancel=False)
    microphone._open()
    assert microphone.is_open and not microphone.echo_cancelling


def test_each_turn_logs_how_it_was_heard(temporary_activity_log: Path) -> None:
    """V-45: Whisper's time, the model and device, and whether echo cancel was on. On 2026-12-01 Whisper took
    ~2.4 s per turn (the GPU was power-capped) and the log could not say which model or device it was."""
    recorder = FakeRecorder(np.ones(16000))
    recorder.last_turn = {"kairo_talked": False}  # type: ignore[attr-defined]
    transcriber = FakeTranscriber("what is my battery")
    transcriber.last_ms, transcriber.language = 2455, "en"  # type: ignore[attr-defined]
    transcriber.model_name, transcriber.device = "large-v3-turbo", "GPU"  # type: ignore[attr-defined]
    microphone = FakeMicrophone()
    microphone.echo_cancelling = True  # type: ignore[attr-defined]
    VoiceSession(recorder, transcriber, speaker=object(), microphone=microphone)._listen_worker(keep_mic_open=True)
    line = json.loads(temporary_activity_log.read_text(encoding="utf-8").splitlines()[-1])
    assert {name: line[name] for name in ("result", "heard_ms", "seconds", "language", "model", "device",
                                          "echo_cancel")} == {
        "result": "heard", "heard_ms": 2455, "seconds": 1.0, "language": "en", "model": "large-v3-turbo",
        "device": "GPU", "echo_cancel": True}


# ---------- Smart Turn and live words (V-49 to V-55, D-63) ----------


class FakeTurn:
    """Smart Turn's answer, decided by the test. Records how much sound it was given each time."""

    def __init__(self, chance: float = 0.9, ready: bool = True, broken: bool = False) -> None:
        self.chance, self.ready, self.broken = chance, ready, broken
        self.heard: list[float] = []

    def probability(self, audio: np.ndarray) -> float:
        if self.broken:
            raise RuntimeError("onnx said no")
        self.heard.append(len(audio) / voice.SAMPLE_RATE)
        return self.chance


def chunks_until_end(turn: object, *parts: tuple[float, float]) -> tuple[int, dict[str, object]]:
    """Talk for 1 s, then quiet: how many 0.1 s pieces the recorder read before the turn ended."""
    read: list[np.ndarray] = []

    def counting(stop_event: threading.Event) -> Iterator[np.ndarray]:
        for chunk in fake_audio(*parts)(stop_event):
            read.append(chunk)
            yield chunk

    recorder = Recorder(counting, gate=voice.SpeechGate(FakeVad()), turn=turn)  # type: ignore[arg-type]
    assert recorder.record_until_silence(threading.Event()) is not None
    return len(read), recorder.last_turn


TALK = ((0.002, 0.3), (0.3, 1.0), (0.002, 5.0))  # 0.3 s calibration, 1 s of talking, then quiet


def test_a_finished_sentence_ends_after_a_short_quiet() -> None:
    """V-49: Smart Turn hears a finished sentence after 0.3 s of quiet: the turn ends then, not after 0.8 s."""
    read, turn = chunks_until_end(FakeTurn(0.9), *TALK)
    assert read == 3 + 10 + 3
    assert turn["ended_by"] == "smart turn" and turn["turn_chance"] == 0.9


def test_an_unfinished_sentence_gets_more_time() -> None:
    """V-50: "Can you open the..." then a pause to think: Kairo waits up to 2 s of quiet, not 0.8 s."""
    read, turn = chunks_until_end(FakeTurn(0.1), *TALK)
    assert read == 3 + 10 + 20 and "ended_by" not in turn


def test_after_a_pause_you_go_on_and_are_judged_again() -> None:
    """V-50: you paused (judged unfinished), went on talking, then finished: one turn, judged twice."""
    judge = FakeTurn(0.1)
    parts = ((0.002, 0.3), (0.3, 1.0), (0.002, 1.0), (0.3, 1.0), (0.002, 5.0))
    read, _turn = chunks_until_end(judge, *parts)
    assert read == 3 + 10 + 10 + 10 + 20 and len(judge.heard) == 2
    assert judge.heard[1] > judge.heard[0]  # the second time it heard the whole turn so far


@pytest.mark.parametrize("judge", [FakeTurn(ready=False), FakeTurn(broken=True), None])
def test_without_smart_turn_the_quiet_decides_as_before(judge: FakeTurn | None) -> None:
    """V-51: model not downloaded, or broken (switched off, never breaking listening): 0.8 s of quiet, as before."""
    read, _turn = chunks_until_end(judge, *TALK)
    assert read == 3 + 10 + 8


def test_smart_turn_reads_what_its_own_code_reads() -> None:
    """V-52: the last 8 s, silence in front if shorter, scaled, then Whisper's 80 x 800 log-mel picture. (The same
    numbers as Smart Turn's own `transformers` code, within 0.000001: checked by hand, D-63.)"""
    short = voice.turn_features(np.full(16000, 0.1, dtype=np.float32))
    long = voice.turn_features(np.concatenate([np.zeros(16000 * 9), np.full(16000, 0.1)]).astype(np.float32))
    assert short.shape == long.shape == (1, 80, 800) and short.dtype == np.float32
    assert np.allclose(short, long, atol=1e-5)  # only the last 8 s count


def test_the_real_smart_turn_model_answers_quickly() -> None:
    """V-52: the real model (skipped until `--download` got it): a probability between 0 and 1, fast."""
    judge = voice.TurnJudge()
    if not judge.ready:
        pytest.skip("Smart Turn is not downloaded (uv run python -m interfaces.voice --download)")
    chance = judge.probability(np.zeros(16000, dtype=np.float32))
    assert 0.0 <= chance <= 1.0


def test_live_words_are_asked_for_every_half_second_while_you_talk() -> None:
    """V-53: the recorder hands over the sound so far every 0.5 s of your turn, growing."""
    recorder = Recorder(fake_audio(*TALK), gate=voice.SpeechGate(FakeVad()))
    sizes: list[float] = []
    recorder.on_speech = lambda audio: sizes.append(len(audio) / voice.SAMPLE_RATE)
    recorder.record_until_silence(threading.Event())
    assert sizes and sizes == sorted(sizes) and len(sizes) >= 2


class LiveTranscriber(FakeTranscriber):
    def __init__(self, text: str, live: str) -> None:
        super().__init__(text)
        self.live = live

    def quick(self, audio: object) -> str:
        return self.live


def test_live_words_become_partial_events_but_never_questions() -> None:
    """V-54: a "partial" event with the words so far; only the final text is "heard" (and sent)."""
    session = VoiceSession(FakeRecorder(np.ones(16000)), LiveTranscriber("open YouTube", "open You"),
                           speaker=object(), microphone=FakeMicrophone())
    session._start = lambda target, *args: target(*args)  # type: ignore[method-assign]
    session._live_words(np.ones(8000, dtype=np.float32))
    session._listen_worker()
    events = drain(session)
    assert ("partial", "open You") in events and events[-1] == ("heard", "open YouTube")


def test_live_words_of_a_turn_that_ended_are_dropped() -> None:
    """V-54: a draft that finishes after its turn ended (the final text is on its way) is not shown."""
    session = VoiceSession(FakeRecorder(np.ones(16000)), LiveTranscriber("x", "old words"),
                           speaker=object(), microphone=FakeMicrophone())
    later: list[Callable[[], None]] = []
    session._start = lambda target, *args: later.append(lambda: target(*args))  # type: ignore[method-assign]
    session._live_words(np.ones(8000, dtype=np.float32))
    session._turn += 1  # the turn ended before the draft was written
    later[0]()
    assert ("partial", "old words") not in drain(session)


def test_quick_drafts_step_aside_for_the_real_text() -> None:
    """V-55: no draft on the CPU, before the model is loaded, or while Whisper is busy with the real text."""
    transcriber = voice.Transcriber()
    assert transcriber.quick(np.ones(16000, dtype=np.float32)) == ""  # not loaded
    transcriber._model, transcriber.device = object(), "CPU"
    assert transcriber.quick(np.ones(16000, dtype=np.float32)) == ""  # the CPU is too slow for drafts
    transcriber.device = "GPU"
    with transcriber._busy:
        assert transcriber.quick(np.ones(16000, dtype=np.float32)) == ""


class PlaybackRecorder(FakeRecorder):
    """Remembers which playback the session gave it."""

    def record_until_silence(self, stop_event: threading.Event, playback: object = None,
                             on_barge_in: object = None) -> object:
        self.playback = playback
        return super().record_until_silence(stop_event, playback, on_barge_in)


class SpeakerWithPlayback:
    def __init__(self) -> None:
        self.playback = object()
        self.said: list[str] = []
        self.stops = 0

    def speak(self, text: str, filler: bool = False) -> None:
        self.said.append(text)

    def stop(self) -> None:
        self.stops += 1


def test_a_call_listens_knowing_when_kairo_talks() -> None:
    """V-56 (D-63): a call listens all the time, so EVERY listen watches Kairo's voice and can be interrupted;
    a Voice question (mic off after) does not need to."""
    speaker = SpeakerWithPlayback()
    recorder = PlaybackRecorder(np.ones(16000))
    session = VoiceSession(recorder, FakeTranscriber("x"), speaker, FakeMicrophone())
    session._listen_worker(keep_mic_open=True)
    assert recorder.playback is speaker.playback
    recorder.on_barge_in()  # type: ignore[operator]
    assert speaker.stops == 1
    session._listen_worker()
    assert recorder.playback is None and recorder.on_barge_in is None


def test_kairos_own_words_while_it_works_are_never_heard_as_mine() -> None:
    """V-56: "Let me check your battery..." said while working, then the answer: both are Kairo's echo."""
    progress = "Let me check your battery and the charger for you now."
    session = VoiceSession(FakeRecorder(np.ones(16000)), FakeTranscriber(progress), SpeakerWithPlayback(),
                           FakeMicrophone())
    session._start = lambda target, *args: target(*args)  # type: ignore[method-assign]
    session.say(progress)
    session._listen_worker(keep_mic_open=True)
    assert drain(session)[-1] == ("nothing", "")
    session.answer("It is at 80 percent and charging.")
    assert session.speaker.said == [progress, "It is at 80 percent and charging."]  # type: ignore[attr-defined]
    assert session.last_spoken.startswith(progress)


# ---------- A spoken "no" during a send's countdown (CD-09, D-64) ----------


@pytest.mark.parametrize("words", ["No.", "no no", "Cancel!", "stop", "wait", "ruko", "mat bhejo", "nahi yaar",
                                   "नहीं", "रुको भाई", "Don't send it"])
def test_a_short_no_cancels_a_countdown(words: str) -> None:
    """CD-09: English, Hinglish and Hindi in its own letters."""
    assert voice.is_cancel_phrase(words)


@pytest.mark.parametrize("words", ["bhej do na", "yes send it", "", "send it to Rahul",
                                   "no I want you to open my notes folder first please"])
def test_other_words_never_cancel(words: str) -> None:
    """CD-09: "na" means please; a long sentence is a new question, not a no."""
    assert not voice.is_cancel_phrase(words)
