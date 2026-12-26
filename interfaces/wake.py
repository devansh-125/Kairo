""""Wake up Kairo" starts a call from any screen (D-45); "Kairo stop" presses the kill switch (D-56).

Layer 5 (interface). A plain module; the desktop app (always on, starts with Windows) runs it in its own thread:
- Ears: ONLY the laptop's built-in mic (the one in Windows' "computer" container), never a Bluetooth headset,
  so earbuds keep their good sound (opening their mic switches them to phone-call quality). Echo cancel is on
  (D-43), so a video on the speakers is not heard as a person.
- Silero VAD cuts the sound into sentences: from just before someone talks until 0.8 s after they stop.
- Only then Whisper (small.en, on the GPU: ~0.2 s) writes the first 3 s, and Kairo checks they START with
  "wake up Kairo" (or how Whisper spells it: Cairo, Kiro...). Anything else is dropped at once: never logged,
  kept or sent. Nothing goes to Claude before the phrase.
- The voice lock (D-66): once my voiceprint exists, only MY voice wakes Kairo. "Kairo stop" works for anyone in
  the room, but not for a voice from the laptop's own speakers (a video): Kairo compares it with what they played.
- "Kairo stop" (or "stop Kairo", the whole sentence) presses the kill switch at once (D-56). While Kairo WORKS
  (an answer is coming), this mic stays open for that phrase only: "Wake up Kairo" does not count then, and
  every other sentence is dropped the same way. A voice can only stop Kairo, never resume it.
- The mic is closed while a call or a Voice question has its own mic (they hear "Kairo stop" themselves,
  chat_view.py), while Kairo is stopped (the kill switch, D-31), while Windows is locked, or when I turn it off
  (right-click the K button).
- The panel (desktop_app.py) gets the whole sentence and starts a call in the BACKGROUND (it never covers what
  Kairo does on my screen; the K button's ring shows the call). The words after the phrase ("Wake up Kairo,
  what's my battery?") are the call's first question.
Tests: WK-01 to WK-15 and K-17 to K-24 in TEST_CASES.md.
"""

import ctypes
import re
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from ctypes import wintypes
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from agent import killswitch
from agent.activity_log import log_event
from interfaces.voice import (
    CHUNK_SECONDS,
    CPU_MODEL,
    MAX_RECORD_SECONDS,
    PLAYED_SLACK_SECONDS,
    PRE_ROLL_CHUNKS,
    QUICK_END_SILENCE_SECONDS,
    SAMPLE_RATE,
    Microphone,
    SpeechGate,
    Transcriber,
    VoiceError,
    com_in_this_thread,
    default_voice_lock,
)
from interfaces.voice_lock import from_the_speakers

WAKE_MODEL = CPU_MODEL           # small.en: English is enough for three words. ~0.2 s on the GPU, 1.7-4 s on the CPU
CHECK_SECONDS = 3.0              # Whisper reads only the first 3 s of each sentence
END_QUIET_CHUNKS = round(QUICK_END_SILENCE_SECONDS / CHUNK_SECONDS)  # 0.8 s without a voice ends a sentence
MIN_VOICED_CHUNKS = 4            # under 0.4 s of voice (a click, a cough) is never read; the phrase has ~1 s
MAX_SENTENCE_CHUNKS = round(MAX_RECORD_SECONDS / CHUNK_SECONDS)
CHECK_EVERY_CHUNKS = 10          # while listening: may Kairo still listen? asked every 1 s
PAUSED_CHECK_SECONDS = 1.0       # while paused: asked every 1 s
RETRY_SECONDS = 5.0              # the mic failed (sleep, unplugged): try again after this
AFTER_WAKE_SECONDS = 3.0         # the call takes the mic; never wake twice from one sentence
CHIME_VOLUME = 0.12
COMPUTER_CONTAINER = "00000000-0000-0000-ffff-ffffffffffff"  # Windows puts every part built into the PC here

# How Whisper may write "Kairo" (Windows' voices came out as Kairo, Kiro, Caro and Carol), and the small
# words that may come before the phrase. Anything else first ("don't wake up Kairo") never wakes Kairo.
KAIRO_SOUNDS = ("kairo", "kairos", "cairo", "kiro", "kyro", "caro", "karo", "carol")
LEAD_WORDS = ("hey", "hi", "hello", "ok", "okay", "oh", "so", "um", "uh", "hmm", "please", "yo")
WAKE = re.compile(rf"^\W*(?:(?:{'|'.join(LEAD_WORDS)})\W+)*wake\W*up\W+(?:{'|'.join(KAIRO_SOUNDS)})\b\W*(?P<rest>.*)$",
                  re.IGNORECASE | re.DOTALL)
NO_BUILT_IN_MIC = ("This PC has no built-in microphone Kairo can use, so \"Wake up Kairo\" is off "
                   "(it never listens through Bluetooth earbuds).")
# "Kairo stop" (D-56): the name and "stop" are the whole sentence, in either order ("Kairo, stop!", "Stop, Kairo",
# "Kairo, please stop now"). "Kairo, stop the music" is a request, not the kill switch, so it does not count.
NAME = rf"(?:{'|'.join(KAIRO_SOUNDS)})"
STOP_FILLERS = ("now", "please", "everything", "it", "right", "immediately", "all", "that", "stop")
KILL = re.compile(rf"^\W*(?:(?:{'|'.join(LEAD_WORDS)})\W+)*"
                  rf"(?:{NAME}\W+(?:please\W+)?stop|(?:stop\W+)+(?:please\W+)?{NAME})"
                  rf"(?:\W+(?:{'|'.join(STOP_FILLERS)}))*\W*$", re.IGNORECASE)


def is_kill_phrase(text: str) -> bool:
    """True when the whole sentence is "Kairo stop" (D-56), the way Whisper may write it."""
    return bool(KILL.match(text.strip()))


def after_wake(text: str) -> str | None:
    """The words after "wake up Kairo" ("" for the phrase alone), or None when the text does not START with it."""
    found = WAKE.match(text.strip())
    return found["rest"].strip() if found else None


def words_after_wake(text: str) -> str:
    """What the call's first question is: the words after the phrase. If the call's own Whisper wrote the phrase
    another way (or in Hindi), the whole sentence is the question; Claude understands it either way."""
    rest = after_wake(text)
    return text if rest is None else rest


def sentences(chunks: Iterable[np.ndarray], gate: Any) -> Iterator[np.ndarray]:
    """Cut the mic's endless 0.1 s pieces into sentences: from 0.5 s before someone talks until 0.8 s
    after they stop (Silero decides what is a voice). Under 0.4 s of voice is never a sentence; at most 30 s."""
    before: deque[np.ndarray] = deque(maxlen=PRE_ROLL_CHUNKS)
    sentence: list[np.ndarray] = []
    voiced = quiet = 0
    for chunk in chunks:
        voice = gate.is_speech(chunk)
        if not sentence:
            before.append(chunk)
            if voice:  # someone started talking: keep the 0.5 s before, so "wake" is never cut
                sentence, voiced, quiet = list(before), 1, 0
                before.clear()
            continue
        sentence.append(chunk)
        voiced += voice
        quiet = 0 if voice else quiet + 1
        if quiet >= END_QUIET_CHUNKS or len(sentence) >= MAX_SENTENCE_CHUNKS:
            if voiced >= MIN_VOICED_CHUNKS:
                yield np.concatenate(sentence)
            sentence = []


# ---------- Which mic: the laptop's own (D-45) ----------


def built_in_microphone(endpoints: Callable[[], list[tuple[str, str]]] | None = None,
                        inputs: Callable[[], list[tuple[int, str]]] | None = None) -> tuple[int, str]:
    """The laptop's own mic: (its number for sounddevice, its Windows name). Only a mic in Windows' "computer"
    container counts, never Bluetooth or USB. A mic array (the laptop's) comes before a headset jack."""
    built_in = [name for name, container in (endpoints or _microphone_endpoints)() if container == COMPUTER_CONTAINER]
    built_in.sort(key=lambda name: "array" not in name.lower())
    devices = (inputs or _input_devices)()
    for name in built_in:
        for index, short_name in devices:
            if short_name.strip() and name.startswith(short_name.strip()):  # Windows' old names stop at 31 letters
                return index, name
    raise VoiceError(NO_BUILT_IN_MIC)


def _microphone_endpoints() -> list[tuple[str, str]]:
    """Every active mic Windows has: (name, container). A container Kairo cannot read is "" (never built in)."""
    import soundcard

    found = []
    with com_in_this_thread():
        for microphone in soundcard.all_microphones():
            try:
                container = _container_of(microphone)
            except Exception:  # noqa: BLE001 - unknown means "not built in": Kairo never guesses towards Bluetooth
                container = ""
            found.append((microphone.name, container))
    return found


def _container_of(microphone: Any) -> str:
    """Which Windows "container" (one physical device: this PC, the earbuds, a webcam) a mic belongs to,
    read from the mic's own property store in ~30 ms (PowerShell took 5 s). soundcard has no public way
    to read it, so this uses its Windows helpers; test_wake.py checks they still work."""
    from soundcard import mediafoundation as windows_audio

    ffi, com = windows_audio._ffi, windows_audio._com
    key = ffi.new("PROPERTYKEY *", [[0x8C7ED206, 0x3F8A, 0x4827, [0xB3, 0xAB, 0xAE, 0x9E, 0x1F, 0xAE, 0xFC, 0x6C]],
                                    2])  # PKEY_Device_ContainerId
    store = ffi.new("IPropertyStore **")
    device = microphone._device_ptr()
    result = device[0][0].lpVtbl.OpenPropertyStore(device[0], 0, store)  # 0 = read only
    com.release(device)
    com.check_error(result)
    value = windows_audio._PropVariant()
    try:
        com.check_error(store[0][0].lpVtbl.GetValue(store[0], key, value.ptr))
    finally:
        com.release(store)
    if value.ptr[0].vt != 72:  # VT_CLSID
        return ""
    return str(uuid.UUID(bytes_le=bytes(ffi.buffer(ffi.cast("char *", value.ptr[0].data), 16))))


def _input_devices() -> list[tuple[int, str]]:
    """The mics sounddevice can open, the same way a call opens the default one (Windows' MME)."""
    import sounddevice

    api = sounddevice.default.hostapi
    return [(index, device["name"]) for index, device in enumerate(sounddevice.query_devices())
            if device["max_input_channels"] > 0 and device["hostapi"] == api]


# ---------- Is Windows locked? ----------


class _SessionInfo(ctypes.Structure):
    """WTSINFOEX_LEVEL1_W: what Windows says about this sign-in, including "locked"."""

    _fields_ = [("SessionId", wintypes.ULONG), ("SessionState", ctypes.c_int), ("SessionFlags", wintypes.LONG),
                ("WinStationName", wintypes.WCHAR * 33), ("UserName", wintypes.WCHAR * 21),
                ("DomainName", wintypes.WCHAR * 18), ("LogonTime", ctypes.c_longlong),
                ("ConnectTime", ctypes.c_longlong), ("DisconnectTime", ctypes.c_longlong),
                ("LastInputTime", ctypes.c_longlong), ("CurrentTime", ctypes.c_longlong),
                ("IncomingBytes", wintypes.DWORD), ("OutgoingBytes", wintypes.DWORD),
                ("IncomingFrames", wintypes.DWORD), ("OutgoingFrames", wintypes.DWORD),
                ("IncomingCompressedBytes", wintypes.DWORD), ("OutgoingCompressedBytes", wintypes.DWORD)]


class _SessionInfoEx(ctypes.Structure):
    _fields_ = [("Level", wintypes.DWORD), ("Data", _SessionInfo)]


def windows_locked() -> bool:
    """True while Windows is locked, so nobody can wake Kairo while I am away. If Kairo cannot tell, it
    counts as locked: Kairo then does not listen (and its menu says why)."""
    try:
        wts = ctypes.windll.wtsapi32
        info = ctypes.POINTER(_SessionInfoEx)()
        size = wintypes.DWORD()
        if not wts.WTSQuerySessionInformationW(None, wintypes.DWORD(0xFFFFFFFF), 25,  # this session, WTSSessionInfoEx
                                               ctypes.byref(info), ctypes.byref(size)):
            return True
    except (AttributeError, OSError):
        return True
    try:
        return info.contents.Level != 1 or info.contents.Data.SessionFlags != 1  # 1 = WTS_SESSIONSTATE_UNLOCK
    finally:
        wts.WTSFreeMemory(info)


# ---------- The chime: "I heard you, talk now" ----------


def chime(play: Callable[[np.ndarray, int], None] | None = None) -> None:
    """Two short, soft notes. Never blocks, and a sound problem never stops the call."""
    sound = np.concatenate([_tone(660, 0.09), _tone(880, 0.13)]) * CHIME_VOLUME
    try:
        (play or _play_sound)(sound.astype(np.float32), SAMPLE_RATE)
    except Exception as error:  # noqa: BLE001 - the chime only helps
        log_event("wake", status="error", action="chime", reason=f"{type(error).__name__}: {error}")


def _tone(frequency: float, seconds: float) -> np.ndarray:
    times = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    fade = np.minimum(1.0, np.minimum(times, seconds - times) / 0.01)  # 10 ms in and out, so it never clicks
    return np.sin(2 * np.pi * frequency * times) * fade


def _play_sound(sound: np.ndarray, rate: int) -> None:
    import sounddevice

    sounddevice.play(sound, rate)  # returns at once; the sound card plays it


# ---------- The listener ----------


class WakeListener:
    """Listens in its own thread: "Wake up Kairo" calls `on_wake(sound)` with the whole sentence; "Kairo stop"
    presses the kill switch (D-56).

    `may_listen()` is the panel's answer to "is Kairo free?" (no call, no Voice question, no answer coming): only
    then does "Wake up Kairo" count. `mic_is_free()`: no call or Voice question has its own mic open; if one has,
    this mic is closed. While Kairo works (not free, mic free) it listens for "Kairo stop" only.
    `enabled` is my switch (right-click the K button). `listening` and `status` are shown on the K button.
    Tests pass a fake microphone, Whisper and speech gate.
    """

    def __init__(self, on_wake: Callable[[np.ndarray], None], may_listen: Callable[[], bool] = lambda: True,
                 microphone: Any = None, transcriber: Any = None, gate: Any = None,
                 find_microphone: Callable[[], tuple[int, str]] = built_in_microphone,
                 locked: Callable[[], bool] = windows_locked, mic_is_free: Callable[[], bool] = lambda: True,
                 voice_lock: Any = None) -> None:
        self.on_wake = on_wake
        self.may_listen = may_listen
        self.mic_is_free = mic_is_free
        self.microphone = microphone  # None: the built-in mic, found when the listener starts
        self.microphone_name = "a test microphone" if microphone else ""
        self.transcriber = transcriber or Transcriber(WAKE_MODEL)
        self.gate = gate or SpeechGate()
        self.find_microphone = find_microphone
        self.locked = locked
        self.voice_lock = voice_lock if voice_lock is not None else default_voice_lock()
        self.enabled = True
        self.listening = False
        self.status = "Getting ready to listen for “Wake up Kairo”…"
        self._closed = threading.Event()
        self._stop = threading.Event()  # set: close the mic now (paused, woke up, or closing)
        self._quiet_until = 0.0         # just woke up: the call has the mic
        self._last_problem = ""         # a problem is logged once, not every 5 s

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self._run, name="wake-word", daemon=True)
        thread.start()
        return thread

    def close(self) -> None:
        self._closed.set()
        self._stop.set()

    def why_not(self) -> str:
        """Why Kairo may not listen right now ("" = it may). Checked every second."""
        if self._closed.is_set():
            return "Closed."
        if not self.enabled:
            return "Not listening: you turned it off."
        if time.monotonic() < self._quiet_until:
            return "Kairo just woke up."
        if killswitch.is_stopped():
            return "Not listening: Kairo is stopped (press Resume)."
        if self.locked():
            return "Not listening: Windows is locked."
        if not self.mic_is_free():
            return "Not listening: a call or a Voice question has the mic (it hears “Kairo stop” too)."
        return ""

    def listening_status(self) -> str:
        """What the K button's menu says while the mic is open: both phrases, or "Kairo stop" only while Kairo works."""
        if self.may_listen():
            return f"Listening for “Wake up Kairo” and “Kairo stop” ({self.microphone_name})."
        return f"Kairo is working: listening only for “Kairo stop” ({self.microphone_name})."

    def _run(self) -> None:
        try:
            self._get_ready()
        except Exception as error:  # noqa: BLE001 - no mic or no model turns off only the wake word
            self._off(str(error) if isinstance(error, VoiceError) else f"{type(error).__name__}: {error}")
            return
        while not self._closed.is_set():
            try:
                reason = self.why_not()
                if reason:
                    self._pause(reason)
                    self._closed.wait(PAUSED_CHECK_SECONDS)
                    continue
                self._listen()
            except Exception as error:  # noqa: BLE001 - a broken mic (sleep, unplugged) must never end the panel
                problem = str(error) if isinstance(error, VoiceError) else f"{type(error).__name__}: {error}"
                self._pause(f"Not listening: {problem} Trying again in {RETRY_SECONDS:.0f} s.")
                self._log_problem(problem)
                self._closed.wait(RETRY_SECONDS)
        self._pause("Closed.")

    def _get_ready(self) -> None:
        if self.microphone is None:
            index, self.microphone_name = self.find_microphone()
            self.microphone = Microphone(device=index)
        self.transcriber.load()
        log_event("wake", action="ready", mic=self.microphone_name, model=getattr(self.transcriber, "model_name", ""),
                  device=getattr(self.transcriber, "device", ""))

    def _listen(self) -> None:
        """Listen until a sentence is one of the phrases, or Kairo may no longer listen."""
        self._stop.clear()
        self.listening = True
        self.status = self.listening_status()
        for sentence in sentences(self._chunks(), self.gate):
            if self._heard(sentence):
                return

    def _chunks(self) -> Iterator[np.ndarray]:
        """The mic's pieces, until Kairo may no longer listen (asked every second)."""
        for count, chunk in enumerate(self.microphone.chunks(self._stop), start=1):
            self._last_problem = ""  # the mic works again: a new problem is worth a log line
            yield chunk
            if count % CHECK_EVERY_CHUNKS == 0:
                if self.why_not():
                    self._stop.set()
                    return
                self.status = self.listening_status()  # Kairo started or finished working

    def _heard(self, sentence: np.ndarray) -> bool:
        """Read the start of one sentence. Neither phrase: it is dropped here, never logged or kept."""
        began = datetime.now() - timedelta(seconds=len(sentence) / SAMPLE_RATE)
        started = time.perf_counter()
        text = self.transcriber.transcribe(sentence[:int(CHECK_SECONDS * SAMPLE_RATE)])
        if is_kill_phrase(text):
            if self._mine(sentence) is not True and self._from_speakers(text, sentence):
                log_event("wake", action="ignored", why="the speakers said it")  # a video said "Kairo stop" (D-66)
                return False
            return self._heard_stop(started)
        if after_wake(text) is None or not self.may_listen():  # while Kairo works, only "Kairo stop" counts
            return False
        if self.why_not() or killswitch.stopped_since(began):  # a phrase from before a stop never wakes Kairo
            return False
        if self._mine(sentence) is False:  # only my voice wakes Kairo (D-66)
            log_event("wake", action="ignored", why="not your voice")  # never the words
            return False
        self._quiet_until = time.monotonic() + AFTER_WAKE_SECONDS
        self._stop.set()  # the call takes the mic
        log_event("wake", action="woke", seconds=round(len(sentence) / SAMPLE_RATE, 1),
                  check_ms=round((time.perf_counter() - started) * 1000))  # never the words
        self.on_wake(sentence)
        return True

    def _mine(self, sentence: np.ndarray) -> bool | None:
        """True: my voice. False: another voice, or the lock could not check it. None: no voiceprint (no lock)."""
        if self.voice_lock is None:
            return None
        try:
            return self.voice_lock.is_me(sentence)
        except Exception as error:  # noqa: BLE001 - the lock cannot check: never wake for an unchecked voice
            self._log_problem(f"The voice lock could not check a voice ({error}).")
            return False

    def _from_speakers(self, text: str, sentence: np.ndarray) -> bool:
        """Did the laptop's own speakers say it (a video), and not a person in the room? (D-66)"""
        played = getattr(self.microphone, "played", None)
        return played is not None and from_the_speakers(
            text, played(len(sentence) / SAMPLE_RATE + PLAYED_SLACK_SECONDS), self.transcriber.transcribe)

    def _heard_stop(self, started: float) -> bool:
        """"Kairo stop": press the kill switch now (D-56). The mic then closes, like for any stop."""
        if not self._closed.is_set() and self.enabled:
            killswitch.stop("voice")  # pressing it again while stopped changes nothing
            log_event("wake", action="stop", check_ms=round((time.perf_counter() - started) * 1000))  # never the words
        return True

    def _pause(self, reason: str) -> None:
        self.listening = False
        self.status = reason
        if self.microphone is not None:
            self.microphone.close()

    def _off(self, problem: str) -> None:
        self._pause(f"“Wake up Kairo” is off: {problem}")
        self._log_problem(problem)

    def _log_problem(self, problem: str) -> None:
        if problem != self._last_problem:
            self._last_problem = problem
            log_event("wake", status="error", action="off", reason=problem)
