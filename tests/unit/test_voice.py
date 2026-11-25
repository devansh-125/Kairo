"""Unit tests for interfaces/voice.py. Cases V-07 to V-14 and V-19 to V-30 in docs/TEST_CASES.md.

No microphone, no speaker and no Whisper model are used: only fakes and numbers.
"""

import io
import json
import threading
import wave
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import pytest

from interfaces import voice
from interfaces.voice import (
    CHUNK_SAMPLES, MODEL_MISSING, Microphone, Playback, Recorder, SpeechDetector, Speaker, Transcriber,
    VoiceError, VoiceSession, clean_transcript, is_echo, is_stop_phrase, loudness_per_chunk, read_wav, rms,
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
        def speak(self, text: str) -> None:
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
