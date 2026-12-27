"""Kairo's ears and mouth: record from the microphone, turn speech into text, and speak answers.

Layer 5 (interface). Everything stays on this laptop:
- Ears: the default Windows microphone, recorded at 16 kHz in 0.1 s pieces. In a call
  the mic stays open until Mute or End (D-21). Audio stays in memory, never saved.
  Silero VAD (the speech detector inside faster-whisper) says whether a piece is a PERSON
  talking, so music and noise never count as speech, and a turn ends after 0.8 s (D-43).
- Speech to text: OpenAI's Whisper, running locally with faster-whisper. On the NVIDIA GPU:
  "large-v3-turbo", Hindi and English (D-43); without a GPU: "small.en" on the CPU.
  Downloaded once (see D-18). Text Whisper invents (in noise, or looping) is dropped.
- Mouth (D-68): Kokoro, an open voice model, makes the sound on this laptop's CPU (interfaces/kokoro.py), sentence
  by sentence, in English or Hinglish with Hindi sounds (interfaces/pronounce.py). Without it: Windows' built-in
  voice, inside a PowerShell process (the text goes in through stdin, never the command line). Python plays
  the sound itself, so Kairo knows exactly how loud it is talking at every moment.
- Echo cancel (D-43): the mic also hears whatever the laptop plays (a video, music, Kairo itself).
  Kairo hears its own speakers from the inside (Windows "loopback") and WebRTC's echo canceller
  takes that sound out of every mic piece first, so a video is never heard as you.
- Calls (D-19, D-21): while Kairo speaks, the mic hears Kairo too (its "echo").
  The recorder compares the mic with what Kairo is playing: echo is ignored and
  never sent to Whisper; if you talk clearly over it, Kairo stops ("barge-in").
- Smart Turn (D-63) hears when you FINISHED a sentence, so a pause to think does not end your turn; and live
  words: what you said so far is shown while you talk.
Download the models once:  uv run python -m interfaces.voice --download  (Whisper, Smart Turn, the voice lock, Kokoro)
Test the microphone:      uv run python -m interfaces.voice --test
- "Wake up Kairo" (D-45, wake.py) uses the same ears on the laptop's built-in mic, and hands the call
  the sentence it heard (VoiceSession.hear).
Tests: V-07 to V-14, V-19 to V-30 and V-33 to V-47 in TEST_CASES.md.
"""

import contextlib
import ctypes
import glob
import io
import itertools
import os
import queue
import re
import subprocess
import sys
import sysconfig
import threading
import time
import wave
from collections import Counter, deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from agent import journal
from agent.activity_log import log_event
from interfaces.voice_lock import VoiceLock, from_the_speakers

SAMPLE_RATE = 16_000            # Whisper wants 16,000 samples per second
CHUNK_SECONDS = 0.1             # the mic is read in pieces of 0.1 s
CHUNK_SAMPLES = int(SAMPLE_RATE * CHUNK_SECONDS)
CALIBRATION_CHUNKS = 3          # the first 0.3 s measures the room's background noise
NOISE_FACTOR = 3.0              # speech must be 3 times louder than the background
MIN_THRESHOLD = 0.01            # ...and never quieter than this
SPEECH_WINDOW_CHUNKS = 5        # speech = at least 3 loud pieces among the last 5 (0.5 s),
SPEECH_LOUD_CHUNKS = 3          # so tiny gaps between syllables do not reset it, but a click never counts
END_SILENCE_SECONDS = 1.2       # stop after 1.2 s of quiet once you have spoken (loudness only)
QUICK_END_SILENCE_SECONDS = 0.8 # ...or 0.8 s when Silero VAD judges the speech (D-43)
NO_SPEECH_TIMEOUT_SECONDS = 8   # give up if you say nothing for 8 s
MAX_RECORD_SECONDS = 30
MIC_SILENT_SECONDS = 3          # no sound at all from the mic for this long = it stopped working
MIC_RETRIES = 2                 # in a call, a mic that stopped is opened again this many times...
MIC_RETRY_SECONDS = 1.0         # ...this long apart, before the call says so (DEVLOG 2026-12-02)

# Barge-in (D-21). Echo = how much of Kairo's own voice the mic hears. Near 0 with earbuds,
# much more with laptop speakers. While Kairo talks, you count as talking only when you are
# louder than BOTH 2x the normal speech bar AND 3x the echo expected right now.
BARGE_IN_FACTOR = 2.0
ECHO_MARGIN = 3.0
ECHO_WINDOW_SECONDS = 0.6       # echo arrives late (Bluetooth adds ~0.2-0.3 s), so look back this far
ECHO_TAIL_SECONDS = 0.5         # after Kairo stops, its last words may still be on their way to the mic
START_ECHO_RATIO = 0.25         # before anything is measured, assume a strong echo (careful start)
ECHO_SAMPLES = 50               # learn the echo from the last 5 s of Kairo talking
MIN_ECHO_SAMPLES = 8
MIN_REFERENCE = 0.02            # only learn while Kairo is really making sound
PRE_ROLL_CHUNKS = 5             # when you interrupt, keep the 0.5 s before, so your first word is not cut
ECHO_WORDS_SHARED = 0.6         # a transcript sharing 60% of its word pairs with Kairo's answer is echo
QUEUE_CHUNKS = 20               # the open mic keeps at most 2 s waiting; older pieces are dropped
PLAYED_HISTORY_CHUNKS = 150     # the voice lock (D-66): what the speakers played in the last 15 s, in memory only
SHORT_PHRASE_WORDS = 6          # another voice's sentence this short may be "Kairo stop" or "no": was it the speakers?
PLAYED_SLACK_SECONDS = 2.0      # the sentence ended a moment ago: look this much further back in the speakers' sound

# Echo cancel against EVERYTHING the laptop plays (D-43, stage 2): a video, music, Kairo's own voice.
ECHO_FRAME = 160                # WebRTC's echo canceller works on 10 ms frames
SPEAKER_SLACK_FRAMES = 2        # the speakers' sound may run 20 ms behind the mic piece; older sound is dropped
SPEAKER_BUFFER_FRAMES = 50      # at most 0.5 s of speaker sound waits to be used
LOOPBACK_START_SECONDS = 3.0    # opening the speakers' loopback takes ~0.1 s; give up after this

GPU_MODEL = "large-v3-turbo"    # on the NVIDIA GPU: multilingual, Hindi + English (D-43)
# Hinglish (D-66): Oriserve's Whisper-Hindi2Hinglish-Apex (Apache 2.0), large-v3-turbo taught to write Hindi the
# WhatsApp way ("ab youtube kholo"). Converted ONCE on this laptop from Oriserve's own files, at this exact version,
# into faster-whisper's format (--download), and kept in %LOCALAPPDATA%\Kairo\models. HEAR_MODEL in config.py.
HINGLISH = "hinglish"
HINGLISH_REPO = "Oriserve/Whisper-Hindi2Hinglish-Apex"
HINGLISH_REVISION = "f3214eed20b4e4d4144e739982d911f87b9cb223"
HINGLISH_LANGUAGE = "en"        # its language token: "en" writes Hinglish in English letters; "hi" wrote garbage
                                # in Devanagari on real Hindi recordings (DEVLOG 2026-12-26). No VOCABULARY_HINT for
                                # it: with the English hint it looped ("Haan.Haan.Haan...").
CPU_MODEL = "small.en"          # without a GPU: the old, smaller English model
MODEL_NAME = CPU_MODEL          # (old name, kept for --download and the tests)
GPU_START_SECONDS = 90          # a broken NVIDIA setup can hang: then the CPU model is used (DEVLOG 2026-11-30)
SPOKEN_LANGUAGES = ("en", "hi") # Whisper's guess must be one of these; anything else is read again as English
# Words Kairo hears often. Telling Whisper about them makes it spell them right.
VOCABULARY_HINT = ("Kairo, YouTube, Chrome, full screen, Downloads, Documents, Desktop, OneDrive, screenshots, "
                   "PDF, resume, folder, file.")

# Whisper's own signs that it invented text (its defaults for "try again"): it thinks nobody spoke,
# or the text repeats itself so much that it squeezes small (a loop like "bread piece, bread piece").
NO_SPEECH_PROBABILITY = 0.6
LOW_CONFIDENCE = -1.0           # average log-probability of the words
MAX_COMPRESSION = 2.4
LOOP_REPEATS = 3                # the same 2+ word phrase 3 times = a loop, not a person

# Smart Turn (D-63): has the person FINISHED their sentence? An 8 MB open model (pipecat-ai, BSD-2) that hears
# HOW a sentence ends (the voice going down, or hanging mid-thought), in 23 languages, Hindi too. Kairo asks it after
# a short quiet; a sentence that sounds unfinished gets more time, so a pause to think no longer cuts you off.
TURN_MODEL_REPO = "pipecat-ai/smart-turn-v3"
TURN_MODEL_FILE = "smart-turn-v3.2-cpu.onnx"
TURN_SECONDS = 8                    # it hears the last 8 s of the turn
TURN_CHECK_SILENCE_SECONDS = 0.3    # ask it after this much quiet...
TURN_LONGEST_SILENCE_SECONDS = 2.0  # ...and if it says "not finished", end anyway after this much quiet
TURN_FINISHED = 0.5                 # its probability that the turn is finished

# Live words (D-63): while you talk, what you have said so far is written every LIVE_WORDS_EVERY_SECONDS, quickly
# (one guess instead of five), and shown on the call screen. The final text is still written the careful way.
LIVE_WORDS_EVERY_SECONDS = 0.5

# Silero VAD (D-43): a piece is speech when its speech probability reaches this.
SPEECH_PROBABILITY = 0.5
VAD_WINDOW = 512                # Silero judges 32 ms at a time
VAD_HISTORY = 16 * VAD_WINDOW   # it looks at the last 0.5 s, so a word is judged with its surroundings
MAX_SPOKEN_CHARACTERS = 600
REST_ON_SCREEN = "The rest is on your screen."
# An answer said while Claude writes it (D-69): its next sentence is awaited this long at most (a brain that died
# mid-answer never keeps the voice waiting), checking for a stop this often.
UTTERANCE_WAIT_SECONDS = 30.0
UTTERANCE_POLL_SECONDS = 0.05

# Kairo's voice. The first one installed is used. Indian English: "Microsoft Heera" or "Microsoft Ravi".
PREFERRED_VOICES = ["Microsoft Zira Desktop", "Microsoft Zira", "Microsoft Heera"]
SPEAKING_RATE = 1  # -10 (slow) to 10 (fast)

STOP_PHRASES = {"stop", "stop talking", "stop listening", "bye", "goodbye", "bye kairo", "bye bye", "exit",
                "hang up", "end call", "that's all", "thats all", "thank you bye", "thanks bye", "never mind"}
# During a send's countdown (D-64), a short "no" cancels it: English, Hinglish, and Hindi in its own letters.
# Not "na": "bhej do na" means "please send it".
CANCEL_WORDS = {"no", "nope", "nah", "cancel", "stop", "wait", "hold", "don't", "dont", "ruko", "ruk", "mat",
                "nahi", "nahin", "nai"}
CANCEL_WORDS_HINDI = ("नहीं", "नही", "रुको", "रुक", "मत", "कैंसल")
CANCEL_MOST_WORDS = 4  # longer sentences are questions, not a "no"
# What Whisper sometimes "hears" in near-silence. Never send these as questions.
# ("bye" is NOT here: it is a real stop phrase. See DEVLOG.)
HALLUCINATIONS = {"you", "thank you", "thanks for watching", ""}

NO_CONSOLE_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MODEL_MISSING = (
    "The speech model is not downloaded yet. On a network where huggingface.co works, run: "
    "uv run python -m interfaces.voice --download"
)


def speak_script() -> str:
    """PowerShell that reads text from stdin and writes it as WAV sound to stdout, in the first
    installed preferred voice. Only fixed values from this file go into the script.
    """
    names = ", ".join(f"'{name}'" for name in PREFERRED_VOICES)
    return (
        "[Console]::InputEncoding = [Text.Encoding]::UTF8; "
        "Add-Type -AssemblyName System.Speech; "
        "$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$installed = $voice.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }; "
        f"foreach ($name in @({names})) {{ if ($installed -contains $name) {{ $voice.SelectVoice($name); break }} }}; "
        f"$voice.Rate = {SPEAKING_RATE}; "
        "$sound = New-Object System.IO.MemoryStream; "
        "$voice.SetOutputToWaveStream($sound); "
        "$voice.Speak([Console]::In.ReadToEnd()); "
        "$bytes = $sound.ToArray(); "
        "$out = [Console]::OpenStandardOutput(); $out.Write($bytes, 0, $bytes.Length); $out.Flush()"
    )


class VoiceError(RuntimeError):
    """A voice problem with a clear message: no microphone, no model, ..."""


# ---------- Plain functions (tested without a mic or a model) ----------


def rms(chunk: np.ndarray) -> float:
    """How loud a piece of audio is (root mean square). Silence is close to 0."""
    return float(np.sqrt(np.mean(np.square(chunk)))) if len(chunk) else 0.0


def loudness_per_chunk(audio: np.ndarray, rate: int) -> list[float]:
    """How loud each 0.1 s of a sound is. Used as the 'reference' for Kairo's echo."""
    size = max(1, int(rate * CHUNK_SECONDS))
    return [rms(audio[start:start + size]) for start in range(0, len(audio), size)]


def read_wav(data: bytes) -> tuple[np.ndarray, int]:
    """WAV bytes (16-bit) to numbers between -1 and 1 (mono), and the sample rate."""
    with wave.open(io.BytesIO(data)) as file:
        rate, channels, width = file.getframerate(), file.getnchannels(), file.getsampwidth()
        frames = file.readframes(file.getnframes())
    if width != 2:
        raise VoiceError("Windows' voice gave an unexpected sound format.")
    audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768
    return audio.reshape(-1, channels).mean(axis=1), rate


def _chunks(seconds: float) -> int:
    """How many 0.1 s chunks make this many seconds (8 s -> 80)."""
    return round(seconds / CHUNK_SECONDS)


class SpeechDetector:
    """Decides, piece by piece, if you are still talking. Fed one loudness value per 0.1 s.

    States: "waiting" (no speech yet), "speaking", "done" (you spoke, then went quiet),
    "nothing" (you never spoke). `threshold` may change while it runs (higher while Kairo speaks).
    """

    def __init__(self, threshold: float, end_silence_seconds: float = END_SILENCE_SECONDS) -> None:
        self.threshold = threshold
        self.end_silence_chunks = _chunks(end_silence_seconds)
        self.heard_speech = False
        # Counted in whole chunks, not seconds: adding 0.1 eighty times gives 7.9999999,
        # not 8.0, so a time limit in seconds might never be reached (see DEVLOG).
        self.chunks = 0
        self.recent: deque[bool] = deque(maxlen=SPEECH_WINDOW_CHUNKS)  # loud or not, for the last 0.5 s
        self.silent_chunks = 0

    def feed(self, level: float) -> str:
        self.chunks += 1
        loud = level >= self.threshold
        self.recent.append(loud)
        if loud:
            self.silent_chunks = 0
            if sum(self.recent) >= SPEECH_LOUD_CHUNKS:
                self.heard_speech = True
        else:
            self.silent_chunks += 1
        if self.heard_speech and self.silent_chunks >= self.end_silence_chunks:
            return "done"
        if self.chunks >= _chunks(MAX_RECORD_SECONDS):
            return "done" if self.heard_speech else "nothing"
        if not self.heard_speech and self.chunks >= _chunks(NO_SPEECH_TIMEOUT_SECONDS):
            return "nothing"
        return "speaking" if self.heard_speech else "waiting"


def clean_transcript(text: str) -> str:
    """Tidy Whisper's text. Returns "" for the phantom words Whisper invents in silence, and for loops."""
    text = " ".join(text.split())
    if _normalize(text) in HALLUCINATIONS or loops(text):
        return ""
    return text


def loops(text: str) -> bool:
    """True if a phrase of 2 or more words comes back LOOP_REPEATS times ("bread piece, bread piece, bread
    piece"): Whisper looping on noise or a video, not a person asking something."""
    words = _normalize(text).split()
    for size in range(2, 6):
        phrases = Counter(tuple(words[start:start + size]) for start in range(len(words) - size + 1))
        if phrases and max(phrases.values()) >= LOOP_REPEATS:
            return True
    return False


def is_trustworthy(segment: Any) -> bool:
    """A piece of Whisper's text it did not invent: not "nobody spoke", and not repeating itself."""
    nobody_spoke = segment.no_speech_prob > NO_SPEECH_PROBABILITY and segment.avg_logprob < LOW_CONFIDENCE
    return not nobody_spoke and segment.compression_ratio <= MAX_COMPRESSION


def is_stop_phrase(text: str) -> bool:
    """True for "stop", "bye", "that's all", ... which end Talk mode."""
    return _normalize(text) in STOP_PHRASES


def is_cancel_phrase(text: str) -> bool:
    """True for a short "no", "cancel", "ruko", "mat bhejo", "नहीं"... (D-64). Only asked during a countdown."""
    if not 0 < len(text.split()) <= CANCEL_MOST_WORDS:
        return False
    return (any(word in CANCEL_WORDS for word in _normalize(text).split())
            or any(word in text for word in CANCEL_WORDS_HINDI))


def is_echo(heard: str, kairo_said: str) -> bool:
    """True if what the mic heard is mostly Kairo's own words (its voice leaked into the mic).

    Compares word PAIRS, not single words: a question shares words with an answer
    ("folders", "downloads"), but rarely whole phrases. Short replies ("yes", "go on") never count.
    """
    heard_pairs = _word_pairs(heard)
    if len(heard_pairs) < 3:
        return False
    said_pairs = set(_word_pairs(kairo_said))
    shared = sum(pair in said_pairs for pair in heard_pairs)
    return shared / len(heard_pairs) >= ECHO_WORDS_SHARED


def speakable(text: str) -> str:
    """Make an answer sound natural: no list dashes, paths read as words, long answers shortened."""
    text = re.sub(r"^\s*[-*•]\s*", "", text, flags=re.MULTILINE)
    text = text.replace("~\\", "your home folder, ").replace("\\", " ")
    text = " ".join(text.split())
    if len(text) > MAX_SPOKEN_CHARACTERS:
        cut = text[:MAX_SPOKEN_CHARACTERS].rsplit(". ", 1)[0]
        text = cut.rstrip(".") + ". " + REST_ON_SCREEN
    return text


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z' ]", "", text.lower()).strip()


def _word_pairs(text: str) -> list[tuple[str, str]]:
    words = _normalize(text).split()
    return list(itertools.pairwise(words))


class SpeechGate:
    """Is the newest 0.1 s a PERSON talking? Silero VAD, the small neural model that ships inside faster-whisper
    (D-43). Loudness alone cannot tell a voice from music, a fan or a door; this can. Runs on the CPU in ~1 ms."""

    def __init__(self, model: Any = None) -> None:
        self._model = model  # tests pass a fake; the real one loads on first use
        self._audio = np.zeros(0, dtype=np.float32)

    def is_speech(self, chunk: np.ndarray) -> bool:
        self._audio = np.concatenate([self._audio, chunk.astype(np.float32)])[-VAD_HISTORY:]
        usable = len(self._audio) // VAD_WINDOW * VAD_WINDOW
        if usable == 0:
            return False
        newest = max(1, len(chunk) // VAD_WINDOW)  # only windows fully inside this chunk, never the one before
        chances = np.asarray(self._vad()(self._audio[-usable:])).reshape(-1)
        return float(chances[-newest:].max()) >= SPEECH_PROBABILITY

    def _vad(self) -> Any:
        if self._model is None:
            from faster_whisper.vad import get_vad_model

            self._model = get_vad_model()
        return self._model


def turn_features(audio: np.ndarray) -> np.ndarray:
    """Sound to what Smart Turn reads, exactly as its own code makes it (checked against `transformers`, D-63):
    the last 8 s (silence added in front if shorter), scaled to mean 0 and spread 1, then Whisper's 80-band
    log-mel picture of it: shape (1, 80, 800)."""
    size = TURN_SECONDS * SAMPLE_RATE
    audio = audio.astype(np.float32)[-size:]
    audio = np.pad(audio, (size - len(audio), 0))
    audio = (audio - audio.mean()) / np.sqrt(audio.var() + 1e-7)
    return _mel_maker()(audio.astype(np.float32), padding=0)[None].astype(np.float32)


_MEL: list[Any] = []


def _mel_maker() -> Any:
    """faster-whisper's log-mel maker for 8 s pieces, made once (it ships with Whisper: no new library)."""
    if not _MEL:
        from faster_whisper.feature_extractor import FeatureExtractor

        _MEL.append(FeatureExtractor(chunk_length=TURN_SECONDS))
    return _MEL[0]


class TurnJudge:
    """Smart Turn v3 (D-63): the probability that you finished your turn, from the sound of it. ~30 ms on the CPU.

    The model is downloaded once with `--download`, never silently. Without it, `ready` is False and the recorder
    simply waits for the quiet, as before.
    """

    def __init__(self, session: Any = None) -> None:
        self._session = session  # tests pass a fake
        self._looked = session is not None

    @property
    def ready(self) -> bool:
        if not self._looked:
            self._looked = True
            self._session = _open_turn_model()
        return self._session is not None

    def probability(self, audio: np.ndarray) -> float:
        if not self.ready:
            return 0.0
        outputs = self._session.run(None, {"input_features": turn_features(audio)})
        return float(np.asarray(outputs[0]).reshape(-1)[0])


def _open_turn_model() -> Any:
    """Smart Turn's model from the local cache, on the CPU, or None if it is not downloaded (logged once)."""
    try:
        from huggingface_hub import hf_hub_download

        path = hf_hub_download(TURN_MODEL_REPO, TURN_MODEL_FILE, local_files_only=True)
    except Exception:  # noqa: BLE001 - not downloaded (or no cache): Kairo waits for the quiet instead
        log_event("voice", smart_turn="missing", fix="uv run python -m interfaces.voice --download")
        return None
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 1  # it is small: one core, so Whisper keeps the others
    return onnxruntime.InferenceSession(path, sess_options=options, providers=["CPUExecutionProvider"])


# ---------- Ears: what the speakers play, and the echo canceller (D-43, stage 2) ----------


class SpeakerSound:
    """What the laptop's speakers are playing right now: a video, music, Kairo's own voice.

    Windows lets a program hear its own speakers from the inside ("WASAPI loopback"). A background
    thread reads that in 10 ms frames; the mic takes the frames of the same moment (take()), so the
    echo canceller knows what to subtract. Nothing playing, or no frame yet, means silence.
    Only the last 0.5 s is kept in memory, never saved.
    """

    def __init__(self, open_loopback: Callable[[], Any] | None = None) -> None:
        self._open_loopback = open_loopback or _default_loopback  # tests pass a fake
        self._frames: deque[np.ndarray] = deque(maxlen=SPEAKER_BUFFER_FRAMES)
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def start(self) -> None:
        """Start hearing the speakers. A problem (no loopback) raises HERE, so the mic knows at once."""
        ready, problems = threading.Event(), []
        threading.Thread(target=self._run, args=(ready, problems), daemon=True).start()
        if not ready.wait(LOOPBACK_START_SECONDS):
            self._stop.set()
            raise VoiceError("Kairo could not hear the speakers (their loopback did not start).")
        if problems:
            raise problems[0]

    def take(self, frames: int) -> np.ndarray:
        """The speakers' sound for one mic piece: `frames` x 10 ms, silence where nothing was played.

        Sound waiting longer than the piece plus 20 ms belongs to a moment that has passed: dropped.
        Echo reaches the mic after the speakers play it (48 ms here), so the canceller must get the
        speakers' sound BEFORE its echo, never after: old speaker sound would come too late.
        """
        with self._lock:
            while len(self._frames) > frames + SPEAKER_SLACK_FRAMES:
                self._frames.popleft()
            ready = [self._frames.popleft() for _ in range(min(frames, len(self._frames)))]
        missing = np.zeros((frames - len(ready)) * ECHO_FRAME, dtype=np.float32)
        return np.concatenate([missing, *ready])

    def close(self) -> None:
        self._stop.set()

    def _push(self, frame: np.ndarray) -> None:
        """One 10 ms frame the speakers played (all channels mixed into one)."""
        sound = np.asarray(frame, dtype=np.float32)
        with self._lock:
            self._frames.append(sound.mean(axis=1) if sound.ndim == 2 else sound)

    def _run(self, ready: threading.Event, problems: list[Exception]) -> None:
        """The background thread: open the loopback, then read it until close()."""
        try:
            with com_in_this_thread(), self._open_loopback() as loopback:
                ready.set()
                while not self._stop.is_set():
                    self._push(loopback.record(numframes=ECHO_FRAME))
        except Exception as error:  # noqa: BLE001 - echo cancel helps; it is never a reason for a call to fail
            if ready.is_set():  # it worked, then stopped (speakers unplugged): silence from now on, logged once
                log_event("voice", echo_cancel="speakers lost", reason=f"{type(error).__name__}: {error}")
            else:
                problems.append(error)
                ready.set()


@contextlib.contextmanager
def com_in_this_thread() -> Iterator[None]:
    """Windows' sound objects (COM) must be switched on in EVERY thread that uses them. soundcard switches COM
    on only in the thread that imports it first, so when sounddevice had already been loaded there, the
    speakers' thread failed with "Error 0x800401f0" and echo cancel was off (DEVLOG 2026-12-02).
    Harmless where COM is already on."""
    try:
        result = ctypes.windll.ole32.CoInitializeEx(None, 0)  # 0 = COINIT_MULTITHREADED
    except (AttributeError, OSError):
        result = -1  # not Windows
    try:
        yield
    finally:
        if result >= 0:  # S_OK or S_FALSE: this thread says when it is done
            ctypes.windll.ole32.CoUninitialize()


def _default_loopback() -> Any:
    """The default speakers, heard from the inside: 16 kHz, 10 ms at a time (the soundcard library)."""
    import warnings

    import soundcard

    warnings.filterwarnings("ignore", category=soundcard.SoundcardRuntimeWarning)  # "data discontinuity": harmless
    speakers = soundcard.get_microphone(soundcard.default_speaker().name, include_loopback=True)
    return speakers.recorder(samplerate=SAMPLE_RATE, blocksize=ECHO_FRAME)


class EchoCanceller:
    """WebRTC's echo canceller (AEC3, the one inside Chrome and Google Meet), from LiveKit's package.

    It learns how the speakers' sound reaches the mic and subtracts it, so what is left is the room:
    you. Measured on 2026-12-01: the echo of a video came out 14.6 dB quieter, and a question asked
    over a loud video was heard exactly. Its noise suppression stays OFF: its leftovers looked like
    speech to Silero (a 9 s false turn). CPU only, about 2 ms per 0.1 s.
    """

    def __init__(self, processor: Any = None) -> None:
        self._processor = processor or _webrtc_processor()  # tests may pass a fake

    def clean(self, heard: np.ndarray, played: np.ndarray) -> np.ndarray:
        """The mic's piece with the speakers' sound of that moment taken out (same length)."""
        cleaned = np.asarray(heard, dtype=np.float32).copy()
        for start in range(0, len(cleaned) - ECHO_FRAME + 1, ECHO_FRAME):
            far = _frame(played[start:start + ECHO_FRAME])
            near = _frame(cleaned[start:start + ECHO_FRAME])
            self._processor.process_reverse_stream(far)  # first what was played...
            self._processor.process_stream(near)         # ...then what the mic heard; changed in place
            cleaned[start:start + ECHO_FRAME] = np.frombuffer(bytes(near.data), dtype=np.int16) / 32768
        return cleaned


def _webrtc_processor() -> Any:
    from livekit import rtc

    return rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=False, high_pass_filter=True,
                                     auto_gain_control=False)


def _frame(sound: np.ndarray) -> Any:
    """10 ms of sound as WebRTC wants it: 16-bit numbers, 16 kHz, one channel."""
    from livekit import rtc

    samples = (np.clip(sound, -1.0, 1.0) * 32767).astype(np.int16)
    return rtc.AudioFrame(samples.tobytes(), SAMPLE_RATE, 1, ECHO_FRAME)


# ---------- Ears: the microphone ----------


class Microphone:
    """The default Windows microphone (or the one given), kept open for a whole call (D-21).

    Opening a Bluetooth headset's mic switches it into "call mode", which takes a moment
    and can cut the sound. So a call opens the mic once and closes it on Mute or End.
    The sound card pushes 0.1 s pieces into a small queue; old pieces are dropped, never saved.
    Each piece is cleaned first: what the speakers played at that moment is taken out (echo
    cancel, D-43), so a video, music or Kairo's own voice is never heard as you. If echo cancel
    cannot run, the mic works without it, as before.
    """

    def __init__(self, echo_cancel: bool = True, device: int | None = None) -> None:
        self._stream: Any = None
        self._pieces: queue.Queue[np.ndarray] = queue.Queue(maxsize=QUEUE_CHUNKS)
        self._lock = threading.Lock()
        self.echo_cancel = echo_cancel  # False: the raw mic (tests)
        self.device = device  # None: Windows' default mic; "Wake up Kairo" passes the built-in one (D-45)
        self._speakers: SpeakerSound | None = None
        self._canceller: EchoCanceller | None = None
        self._played: deque[np.ndarray] = deque(maxlen=PLAYED_HISTORY_CHUNKS)  # what the speakers played, per piece

    @property
    def is_open(self) -> bool:
        return self._stream is not None

    @property
    def echo_cancelling(self) -> bool:
        """True while each piece is being cleaned (for the log and --test)."""
        return self._canceller is not None

    def played(self, seconds: float) -> np.ndarray:
        """What the speakers played during the last `seconds` (the same moments as the mic's pieces), so the voice
        lock can tell a video from a person (D-66). Empty without echo cancel: then Kairo cannot tell."""
        pieces = list(self._played)[-max(1, round(seconds / CHUNK_SECONDS)):]
        return np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)

    def chunks(self, stop_event: threading.Event) -> Iterator[np.ndarray]:
        """0.1 s pieces of what you say from now on, until `stop_event` is set."""
        with self._lock:  # never reopen a mic that Mute or End just closed
            if stop_event.is_set():
                return
            self._open()
        self._drop_waiting()  # sound from before (while Kairo was thinking) is old news
        waited = 0.0
        while not stop_event.is_set():
            try:
                yield self._pieces.get(timeout=0.2)
                waited = 0.0
            except queue.Empty:
                waited += 0.2
                if waited >= MIC_SILENT_SECONDS and self.is_open:
                    raise VoiceError("The microphone stopped sending sound. Is it still connected?") from None

    def close(self) -> None:
        with self._lock:
            if self._stream is not None:
                self._stream.close()
                self._stream = None
        self._stop_echo_cancel()
        self._drop_waiting()
        self._played.clear()

    def _open(self) -> None:
        if self._stream is not None:
            return
        import sounddevice  # imported here, so tests and the terminal never need a sound card

        if self.echo_cancel:
            self._start_echo_cancel()  # before the first piece arrives
        try:
            stream = sounddevice.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", device=self.device,
                                             blocksize=CHUNK_SAMPLES, callback=self._on_sound)
            stream.start()
        except (sounddevice.PortAudioError, OSError) as error:
            self._stop_echo_cancel()
            raise VoiceError(f"I could not use the microphone. Is one connected and allowed? ({error})") from error
        self._stream = stream

    def _start_echo_cancel(self) -> None:
        """Hear the speakers and start the canceller. Any problem: the raw mic, as before (logged once)."""
        try:
            speakers = SpeakerSound()
            canceller = EchoCanceller()
            speakers.start()
        except Exception as error:  # noqa: BLE001 - echo cancel helps; it is never a reason for a call to fail
            self._echo_cancel_off(error)
            return
        self._speakers, self._canceller = speakers, canceller

    def _stop_echo_cancel(self) -> None:
        speakers, self._speakers, self._canceller = self._speakers, None, None
        if speakers:
            speakers.close()

    def _echo_cancel_off(self, error: Exception) -> None:
        self._stop_echo_cancel()
        log_event("voice", echo_cancel="off", reason=f"{type(error).__name__}: {error}")

    def _on_sound(self, data: np.ndarray, _frames: int, _time: Any, _status: Any) -> None:
        """Runs in the sound card's own thread: clean the piece, then put it in the queue."""
        piece = data[:, 0].copy()
        speakers, canceller = self._speakers, self._canceller  # close() may clear them meanwhile
        if speakers and canceller:
            try:
                played = speakers.take(len(piece) // ECHO_FRAME)
                piece = canceller.clean(piece, played)
                self._played.append(played)
            except Exception as error:  # noqa: BLE001 - an error here would end the mic's stream: go on raw
                self._echo_cancel_off(error)
        try:
            self._pieces.put_nowait(piece)
        except queue.Full:  # nobody is reading (Kairo is thinking): drop the oldest piece
            with contextlib.suppress(queue.Empty):
                self._pieces.get_nowait()
            with contextlib.suppress(queue.Full):
                self._pieces.put_nowait(piece)

    def _drop_waiting(self) -> None:
        with contextlib.suppress(queue.Empty):
            while True:
                self._pieces.get_nowait()


class Playback:
    """What Kairo is saying out loud right now, as loudness per 0.1 s.

    The recorder asks it two things: is Kairo's voice in the air (playing, or just stopped)?
    And how loud was Kairo in the last 0.6 s (that is the echo the mic may hear now)?
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock  # tests pass a fake clock
        self._lock = threading.Lock()
        self._levels: list[float] = []
        self._started: float | None = None
        self._ended: float | None = None
        self._turn = 0

    def start(self, levels: list[float]) -> int:
        """Kairo starts playing a sound. Returns a turn number for finish()."""
        with self._lock:
            self._turn += 1
            self._levels, self._started, self._ended = levels, self.clock(), None
            return self._turn

    def finish(self, turn: int) -> None:
        """The sound ended or was stopped. An old turn finishing never ends a newer one."""
        with self._lock:
            if turn == self._turn and self._ended is None:
                self._ended = self.clock()

    def active(self) -> bool:
        with self._lock:
            if self._started is None:
                return False
            return self._ended is None or self.clock() - self._ended < ECHO_TAIL_SECONDS

    def reference_level(self) -> float:
        """The loudest Kairo played in the last ECHO_WINDOW_SECONDS (0 when Kairo is quiet)."""
        with self._lock:
            if self._started is None:
                return 0.0
            now = self.clock() if self._ended is None else min(self.clock(), self._ended)
            position = now - self._started
            first = max(0, int((position - ECHO_WINDOW_SECONDS) / CHUNK_SECONDS))
            last = int(position / CHUNK_SECONDS)
            return max(self._levels[first:last + 1], default=0.0)


class _Silence:
    """Used when nothing is playing (Voice mode)."""

    def active(self) -> bool:
        return False

    def reference_level(self) -> float:
        return 0.0


class Recorder:
    """Records until you stop talking. Remembers the room's noise and Kairo's echo between turns.

    `level` is the live loudness (0 to about 0.3), read by the call screen to animate the orb.
    `last_turn` has a few numbers about the last recording, for the activity log (D-21).
    With a `turn` judge (Smart Turn, D-63), the turn ends after TURN_CHECK_SILENCE_SECONDS of quiet if it sounds
    finished, else after TURN_LONGEST_SILENCE_SECONDS. `on_speech(audio so far)` is called every
    LIVE_WORDS_EVERY_SECONDS while you talk (live words, D-63).
    """

    def __init__(self, chunk_source: Callable[[threading.Event], Iterator[np.ndarray]],
                 gate: SpeechGate | None = None, turn: TurnJudge | None = None) -> None:
        self.chunk_source = chunk_source  # the Microphone, or fake audio in tests
        self.gate = gate                  # Silero VAD (D-43); without it, loudness alone decides
        self.turn = turn                  # Smart Turn (D-63); only with the gate (both judge a PERSON's voice)
        self.on_speech: Callable[[np.ndarray], None] | None = None
        self.speech_level = 0.0           # this piece's loudness, or 0 when the gate says it is not a person
        self.level = 0.0
        self.noise_floor: float | None = None
        self.echo_ratios: deque[float] = deque(maxlen=ECHO_SAMPLES)
        self.last_turn: dict[str, Any] = {}

    @property
    def echo_ratio(self) -> float:
        """How loud Kairo's echo is in the mic, compared with Kairo's own sound (0 = no echo).

        The median, not the maximum: if you talk while it is learning, that only
        moves a few samples, not the middle one.
        """
        if len(self.echo_ratios) < MIN_ECHO_SAMPLES:
            return START_ECHO_RATIO
        return float(np.median(self.echo_ratios))

    def record_until_silence(self, stop_event: threading.Event, playback: Any = None,
                             on_barge_in: Callable[[], None] | None = None) -> np.ndarray | None:
        """Your words as audio, or None if you said nothing. Never written to disk.

        While `playback` says Kairo is talking, the mic mostly hears Kairo itself. That sound
        is NOT kept (the bug where Kairo answered its own words, see DEVLOG), unless you talk
        over Kairo: then `on_barge_in()` is called once, and your words are kept together
        with the 0.5 s just before, so your first word is not cut.
        """
        playback = playback or _Silence()
        kept: list[np.ndarray] = []                                   # sent to Whisper
        recent: deque[np.ndarray] = deque(maxlen=PRE_ROLL_CHUNKS)     # the last 0.5 s while Kairo talks
        calibration: list[float] = []
        detector: SpeechDetector | None = None
        interrupted = kairo_was_talking = False
        self.last_turn = {"kairo_talked": False, "interrupted": False}
        try:
            for chunk in self.chunk_source(stop_event):
                self.level = rms(chunk)
                self.speech_level = self.level if self.gate is None or self.gate.is_speech(chunk) else 0.0
                if playback.active() and not interrupted:
                    kairo_was_talking = True
                    detector = detector or self._detector()
                    recent.append(chunk)
                    if self._hears_you_over_kairo(detector, playback.reference_level()):
                        interrupted = True
                        kept = kept + list(recent) if kept else list(recent)
                        if on_barge_in:
                            on_barge_in()
                    continue
                if kairo_was_talking and not interrupted:
                    # Kairo finished and you did not interrupt: all of that was Kairo. Start fresh.
                    kairo_was_talking = False
                    recent.clear()
                    detector = self._detector()
                if detector is None:
                    calibration.append(self.level)
                    if len(calibration) == CALIBRATION_CHUNKS:  # the first 0.3 s: measure the room
                        self.noise_floor = float(np.mean(calibration))
                        detector = self._detector()
                    continue
                kept.append(chunk)
                detector.threshold = self._normal_threshold()
                state = detector.feed(self.speech_level)
                if state == "done" or (state == "speaking" and self._sounds_finished(detector, kept)):
                    break
                if state == "speaking" and self.on_speech and detector.chunks % _chunks(LIVE_WORDS_EVERY_SECONDS) == 0:
                    self.on_speech(np.concatenate(kept))
                if state == "nothing":
                    return None
        finally:
            self.level = 0.0
            self.last_turn.update(interrupted=interrupted, noise_floor=round(self.noise_floor or 0.0, 4),
                                  echo_ratio=round(self.echo_ratio, 3))
        if detector is None or not detector.heard_speech or not kept:
            return None
        return np.concatenate(kept)

    @property
    def end_silence(self) -> float:
        """How much quiet ends a turn when nothing else decides: longer with Smart Turn, which ends it sooner
        when it hears a finished sentence (D-63)."""
        if self.gate is None:
            return END_SILENCE_SECONDS
        return TURN_LONGEST_SILENCE_SECONDS if self._judging() else QUICK_END_SILENCE_SECONDS

    def _judging(self) -> bool:
        return self.gate is not None and self.turn is not None and self.turn.ready

    def _sounds_finished(self, detector: SpeechDetector, kept: list[np.ndarray]) -> bool:
        """After exactly TURN_CHECK_SILENCE_SECONDS of quiet: does Smart Turn hear a finished sentence? A broken
        model is switched off for good (logged), and the quiet decides again: listening never breaks."""
        if detector.silent_chunks != _chunks(TURN_CHECK_SILENCE_SECONDS) or not self._judging():
            return False
        try:
            chance = self.turn.probability(np.concatenate(kept))  # type: ignore[union-attr]
        except Exception as error:  # noqa: BLE001 - a broken model must never break listening
            log_event("voice", smart_turn="off", reason=type(error).__name__)
            self.turn = None
            detector.end_silence_chunks = _chunks(QUICK_END_SILENCE_SECONDS)
            return False
        self.last_turn["turn_chance"] = round(chance, 2)
        if chance >= TURN_FINISHED:
            self.last_turn["ended_by"] = "smart turn"
            return True
        return False

    def _hears_you_over_kairo(self, detector: SpeechDetector, reference: float) -> bool:
        """One 0.1 s piece while Kairo talks. True once you are clearly talking over Kairo."""
        bar = max(self._normal_threshold() * BARGE_IN_FACTOR, self.echo_ratio * reference * ECHO_MARGIN)
        detector.threshold = bar
        detector.feed(self.speech_level)
        if self.level < bar and reference >= MIN_REFERENCE:
            self.echo_ratios.append(self.level / reference)  # this piece is Kairo's echo: learn how loud it is
        if self.level >= self.last_turn.get("loudest_while_kairo_talked", -1.0):
            self.last_turn.update(kairo_talked=True, loudest_while_kairo_talked=round(self.level, 3),
                                  bar=round(bar, 3))
        if not detector.heard_speech:
            detector.chunks = 0  # while Kairo talks, the "you said nothing" clock has not started
        return detector.heard_speech

    def _normal_threshold(self) -> float:
        return max(MIN_THRESHOLD, (self.noise_floor or 0.0) * NOISE_FACTOR)

    def _detector(self) -> SpeechDetector:
        return SpeechDetector(self._normal_threshold(), self.end_silence)


# ---------- Speech to text: Whisper ----------


class Transcriber:
    """Whisper on this laptop. Loads the model the first time it is needed (a few seconds).

    No model name: the best this laptop can run: HEAR_MODEL from config.py (the Hinglish model, D-66) on the NVIDIA
    GPU, else large-v3-turbo (D-43), else small.en on the GPU, else small.en on the CPU. `device`, `model_name` and
    `last_ms` say what was used.
    """

    def __init__(self, model_name: str | None = None) -> None:
        self.requested = model_name
        self.model_name = model_name or ""
        self.device = ""
        self.language = ""
        self.last_ms = 0
        self._model: Any = None
        self._lock = threading.Lock()
        self._busy = threading.Lock()  # one Whisper pass at a time: live words step aside for the real text

    @property
    def multilingual(self) -> bool:
        """Whisper guesses Hindi or English per sentence. Not for the Hinglish model: it always writes Hinglish."""
        return bool(self.model_name) and not self.model_name.endswith(".en") and self.model_name != HINGLISH

    @property
    def language_token(self) -> str:
        return HINGLISH_LANGUAGE if self.model_name == HINGLISH else "en"

    def load(self) -> None:
        """Load the model from the local cache. Never downloads silently."""
        with self._lock:
            if self._model is not None:
                return
            choices = [self.requested] if self.requested else [*dict.fromkeys((_hear_model(), GPU_MODEL)), CPU_MODEL]
            downloaded = [(name, path) for name in choices if (path := _cached_model(name))]
            if not downloaded:
                raise VoiceError(MODEL_MISSING)
            for name, path in downloaded:  # the GPU first, for every model that is here
                model = _open_on_gpu(path)
                if model is not None:
                    self._model, self.device, self.model_name = model, "GPU", name
                    return
            name, path = downloaded[-1]  # no GPU: the smallest model that is here, on the CPU
            self._model, self.device, self.model_name = _open_on_cpu(path), "CPU", name

    def transcribe(self, audio: np.ndarray, hint: str = VOCABULARY_HINT) -> str:
        """Speech (16 kHz numbers) to text, without the pieces Whisper invented."""
        self.load()
        started = time.perf_counter()
        options = {"beam_size": 5, "initial_prompt": self._hint(hint), "condition_on_previous_text": False}
        with self._busy:
            text, language = self._write(audio, self.multilingual, options)
            if language not in SPOKEN_LANGUAGES:  # a wild guess (Welsh for a cough) is read again as English
                text, language = self._write(audio, False, options)
        self.language, self.last_ms = language, round((time.perf_counter() - started) * 1000)
        return text

    def quick(self, audio: np.ndarray) -> str:
        """Live words (D-63): a fast first draft of what you said so far (one guess, not five). Only on the GPU,
        only when Whisper is free: "" otherwise, so the real text is never kept waiting long."""
        if self._model is None or self.device != "GPU" or not self._busy.acquire(blocking=False):
            return ""
        try:
            options = {"beam_size": 1, "initial_prompt": self._hint(VOCABULARY_HINT), "condition_on_previous_text": False}
            return self._write(audio, self.multilingual, options)[0]
        finally:
            self._busy.release()

    def _hint(self, hint: str) -> str | None:
        """Words that help Whisper spell Kairo's names, except for the Hinglish model (it loops with them)."""
        return None if self.model_name == HINGLISH else hint

    def _write(self, audio: np.ndarray, detect: bool, options: dict[str, Any]) -> tuple[str, str]:
        """One pass of Whisper: the trustworthy text, and its language. With `detect`, the language
        (Hindi, English or another) is found in the same encoder pass that writes the words (D-43)."""
        engine = getattr(self._model, "model", None)
        if detect and engine is not None:
            engine.language = ""  # never the language of the sentence before
        segments, info = self._model.transcribe(audio, language=self.language_token, multilingual=detect, **options)
        text = " ".join(segment.text for segment in segments if is_trustworthy(segment)).strip()  # runs Whisper
        heard = getattr(engine, "language", "") if detect else ""
        return text, heard or info.language


def _hear_model() -> str:
    from config import HEAR_MODEL

    return HEAR_MODEL


def hinglish_folder() -> Path:
    return journal.data_dir() / "models" / "whisper-hinglish-apex"


def convert_hinglish() -> Path:
    """Make the Hinglish model once (--download): Oriserve's files at HINGLISH_REVISION, converted by CTranslate2's own
    converter into faster-whisper's format. The converter needs PyTorch, so it runs in a temporary tool environment
    (uvx) that is NOT part of Kairo: Kairo itself never installs PyTorch."""
    folder = hinglish_folder()
    subprocess.run(["uvx", "--from", "ctranslate2==4.9.1", "--with", "transformers<5", "--with", "torch",
                    "ct2-transformers-converter", "--model", HINGLISH_REPO, "--revision", HINGLISH_REVISION,
                    "--output_dir", str(folder), "--quantization", "float16",
                    "--copy_files", "tokenizer.json", "preprocessor_config.json"], check=True,
                   env={**os.environ, "HF_HUB_DISABLE_XET": "1"})  # the newer "xet" download stalled at 0 MB here
    return folder


def _cached_model(name: str) -> str:
    """The model's folder if it is already downloaded, else ""."""
    from faster_whisper.utils import download_model

    if name == HINGLISH:
        return str(hinglish_folder()) if (hinglish_folder() / "model.bin").exists() else ""

    try:
        return download_model(name, local_files_only=True)
    except Exception:  # noqa: BLE001 - not in the cache (faster-whisper raises several kinds)
        return ""


def use_nvidia_runtime() -> list[str]:
    """Tell Windows where NVIDIA's CUDA files are (the nvidia-cublas/cudnn packages, D-43), before Whisper's
    engine looks for them. Without them the GPU attempt failed or hung, and Kairo used the CPU."""
    folders = sorted(glob.glob(os.path.join(sysconfig.get_paths()["purelib"], "nvidia", "*", "bin")))
    for folder in folders:
        os.add_dll_directory(folder)
    if folders and folders[0] not in os.environ.get("PATH", ""):
        os.environ["PATH"] = os.pathsep.join([*folders, os.environ.get("PATH", "")])
    return folders


def _open_on_gpu(path: str) -> Any:
    """The model on the NVIDIA GPU, or None. Tried in a helper thread with a time limit: a broken NVIDIA
    setup can hang forever (it did on 2026-11-30), and a call must never hang with it."""
    use_nvidia_runtime()
    import ctranslate2

    if ctranslate2.get_cuda_device_count() == 0:
        return None
    opened: dict[str, Any] = {}

    def attempt() -> None:
        from faster_whisper import WhisperModel

        try:
            model = _hear_languages(WhisperModel(path, device="cuda", compute_type="float16"))
            list(model.transcribe(np.zeros(SAMPLE_RATE // 2, dtype=np.float32), language="en")[0])  # test run
            opened["model"] = model
        except Exception:  # noqa: BLE001, S110 - any GPU problem means: use the CPU
            pass

    helper = threading.Thread(target=attempt, daemon=True)
    helper.start()
    helper.join(GPU_START_SECONDS)
    return opened.get("model")


def _open_on_cpu(path: str) -> Any:
    from faster_whisper import WhisperModel

    return _hear_languages(WhisperModel(path, device="cpu", compute_type="int8"))


class _LanguageHeard:
    """Whisper's engine, noting the language it detects for each sentence.

    With the language open (Hindi + English, D-43), faster-whisper 1.2 ran Whisper's heavy encoder TWICE per
    sentence: once to guess the language, once to write (an extra ~1.1 s on a power-capped GPU, DEVLOG
    2026-12-01). Its own option `multilingual=True` detects the language from the SAME pass that writes, but
    does not say which language it found; this wrapper notes it. Everything else goes to the engine as is.
    """

    def __init__(self, engine: Any) -> None:
        self._engine = engine
        self.language = ""

    def detect_language(self, *arguments: Any, **options: Any) -> Any:
        results = self._engine.detect_language(*arguments, **options)
        self.language = results[0][0][0][2:-2]  # "<|hi|>" -> "hi"
        return results

    def __getattr__(self, name: str) -> Any:
        return getattr(self._engine, name)


def _hear_languages(model: Any) -> Any:
    """The model, with its engine noting each detected language (_LanguageHeard)."""
    model.model = _LanguageHeard(model.model)
    return model


# ---------- Mouth: Kokoro (or Windows' voice) makes the sound, Python plays it ----------


class Utterance:
    """Words that arrive while Claude is still writing them (D-69): add() each sentence as it comes, end() when the
    block is done. The Speaker says them in order, one after the other, as ONE thing in its queue."""

    def __init__(self, on_add: Callable[[str], None] | None = None) -> None:
        self._texts: queue.Queue[str | None] = queue.Queue()
        self._on_add = on_add  # the session remembers each sentence, so its echo is never taken for me

    def add(self, text: str) -> None:
        if self._on_add:
            self._on_add(text)
        self._texts.put(text)

    def end(self) -> None:
        self._texts.put(None)

    def texts(self, stopped: threading.Event, wait_seconds: float | None = None) -> Iterator[str]:
        """Each sentence as it comes. Ends at end(), at a stop, or after wait_seconds with nothing new (a brain
        that died mid-answer never leaves the voice waiting forever)."""
        limit = UTTERANCE_WAIT_SECONDS if wait_seconds is None else wait_seconds
        quiet_since = time.monotonic()
        while not stopped.is_set() and time.monotonic() - quiet_since < limit:
            try:
                text = self._texts.get(timeout=UTTERANCE_POLL_SECONDS)
            except queue.Empty:
                continue
            if text is None:
                return
            quiet_since = time.monotonic()
            yield text


class Speaker:
    """Kairo's voice. Playing the sound ourselves (not letting Windows play it) means
    `playback` always knows how loud Kairo is right now, and stopping is instant.
    The natural voice (Kokoro, D-68) says an answer sentence by sentence: the next sentence is made while one plays,
    so the first sound comes after one sentence, not the whole answer. Without it: Windows' voice, the whole answer.
    Never two voices at once: sentences wait their turn, in order, and a new one never cuts the one
    playing ("Let me check your battery." is finished before the answer, D-43). Only a filler
    ("One moment.") gives way at once when real words are ready. stop() ends the one playing AND
    every one waiting (talking over Kairo, hanging up, the kill switch).
    """

    def __init__(self, voice: Any = None) -> None:
        self.playback = Playback()
        self._process: subprocess.Popen[bytes] | None = None
        self._voice = voice                     # the natural voice (D-68); None = decided on first use
        self._voice_decided = voice is not None
        self._deciding = threading.Lock()
        # One stop flag per thing said. A shared flag could be cleared by the next answer
        # before "One moment." noticed it, and then both would play at once.
        self._stopped = threading.Event()
        self._line = threading.Condition()  # the queue of things to say
        self._tickets = 0       # the next place in the queue
        self._serving = 0       # whose turn it is
        self._stops = 0         # stop() presses: anything waiting from before one is dropped
        self._filler_playing = False

    def speak(self, text: str | Utterance, filler: bool = False) -> None:
        """Speak after what is already queued, and wait until finished or stopped (from a background thread).
        An Utterance is said sentence by sentence as its words arrive (D-69)."""
        with self._line:
            place, stops = self._tickets, self._stops
            self._tickets += 1
            if self._filler_playing:
                self._stopped.set()  # "One moment." gives way to real words
            while self._serving != place:
                self._line.wait()
            stopped = self._stopped = threading.Event()
            self._filler_playing = filler
        try:
            if stops != self._stops:  # stop() was pressed while this waited
                return
            texts = text.texts(stopped) if isinstance(text, Utterance) else [text]
            pieces = (piece for one in texts for piece in self._pieces(speakable(one)))
            for audio, rate in self._made_ahead(pieces, stopped):
                if len(audio) and not stopped.is_set():
                    self._play(audio, rate, stopped)
        finally:
            with self._line:
                self._filler_playing = False
                self._serving += 1
                self._line.notify_all()

    def stop(self) -> None:
        with self._line:
            self._stops += 1
            self._stopped.set()
        if self._process and self._process.poll() is None:
            self._process.kill()

    def load(self) -> None:
        """Load the natural voice now (a call does this in the background), so the first answer is quick."""
        voice = self._natural()
        if voice is not None:
            try:
                voice.load()
            except Exception as error:  # noqa: BLE001 - a broken model file: Windows' voice, and say why in the log
                self._give_up_natural(error)

    def _natural(self) -> Any:
        """The natural voice (VOICE in config.py), or None for Windows' voice. Decided once, on first use."""
        with self._deciding:
            if not self._voice_decided:
                from interfaces import kokoro

                self._voice = kokoro.natural_voice()
                self._voice_decided = True
            return self._voice

    def _give_up_natural(self, error: Exception) -> None:
        log_event("voice", natural_voice="failed", reason=f"{type(error).__name__}: {error}"[:200])
        with self._deciding:
            self._voice = None

    def _pieces(self, text: str) -> list[str]:
        """What _synthesize makes one at a time: Kokoro's symbols per sentence, or the whole text for Windows."""
        voice = self._natural()
        if voice is None:
            return [text]
        try:
            return voice.pieces(text)
        except Exception as error:  # noqa: BLE001 - the model did not load: Windows' voice says it
            self._give_up_natural(error)
            return [text]

    def _made_ahead(self, pieces: Iterable[str], stopped: threading.Event) -> Iterator[tuple[np.ndarray, int]]:
        """Each piece's sound, in order. The next piece is made while this one plays (D-68). The pieces may still be
        coming (an Utterance, D-69): the maker waits for the next one in the background, never the one playing."""
        source = iter(pieces)

        def next_sound() -> tuple[np.ndarray, int] | None:
            piece = next(source, None)  # may wait for Claude to write the next sentence
            return None if piece is None else self._synthesize(piece)

        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="kairo-voice") as maker:
            coming = maker.submit(next_sound)
            while True:
                sound = coming.result()
                if sound is None or stopped.is_set():
                    return
                coming = maker.submit(next_sound)
                yield sound

    def _synthesize(self, piece: str) -> tuple[np.ndarray, int]:
        """One piece's sound: the natural voice from Kokoro's symbols, or Windows' voice from text."""
        voice = self._natural()
        if voice is None:
            return self._windows_voice(piece)
        try:
            return voice.sound(piece)
        except Exception as error:  # noqa: BLE001 - this piece is skipped (its symbols are not text for Windows)
            log_event("voice", natural_voice="piece failed", reason=type(error).__name__)
            return np.zeros(0, dtype=np.float32), 0

    def _windows_voice(self, text: str) -> tuple[np.ndarray, int]:
        """Text to sound, made by Windows' voice in a separate PowerShell process."""
        self._process = subprocess.Popen(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", speak_script()],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=NO_CONSOLE_WINDOW,
        )
        wav_bytes, _ = self._process.communicate(text.encode("utf-8"))  # text in through stdin, never the command
        if self._process.returncode != 0 or not wav_bytes:  # stopped, or Windows' voice failed
            return np.zeros(0, dtype=np.float32), 0
        return read_wav(wav_bytes)

    def _play(self, audio: np.ndarray, rate: int, stopped: threading.Event) -> None:
        import sounddevice

        position = 0
        done = threading.Event()

        def fill(output: np.ndarray, frames: int, _time: Any, _status: Any) -> None:
            """Runs in the sound card's thread: hand it the next piece of Kairo's voice."""
            nonlocal position
            output.fill(0)
            if stopped.is_set():
                raise sounddevice.CallbackAbort  # stop at once, drop what is still buffered
            part = audio[position:position + frames]
            output[:len(part), 0] = part
            position += frames
            if position >= len(audio):
                raise sounddevice.CallbackStop  # finish playing what is buffered, then end

        turn = self.playback.start(loudness_per_chunk(audio, rate))
        try:
            with sounddevice.OutputStream(samplerate=rate, channels=1, dtype="float32", callback=fill,
                                          finished_callback=done.set):
                done.wait(timeout=len(audio) / rate + 5)
        except (sounddevice.PortAudioError, OSError) as error:
            raise VoiceError(f"I could not play sound. Are speakers or earbuds connected? ({error})") from error
        finally:
            self.playback.finish(turn)


# ---------- A voice session: listen, speak, or both at once (a call) ----------


def default_voice_lock() -> Any:
    """The voice lock (D-66), unless VOICE_LOCK in config.py turns it off. Without a voiceprint it lets every voice
    through, as before."""
    from config import VOICE_LOCK

    return VoiceLock() if VOICE_LOCK else None


class VoiceSession:
    """Runs listening and speaking in background threads and reports through a queue.

    Events: ("status", "loading" | "ready" | "listening" | "transcribing" | "speaking"),
    ("partial", words so far) while you talk (D-63), ("heard", text), ("nothing", ""), ("error", message), and
    ("someone", text): a person in the room who is not me (the voice lock, D-66), who may only stop or cancel.
    A voice from the laptop's own speakers (a video) is never reported.
    """

    def __init__(self, recorder: Any = None, transcriber: Any = None, speaker: Any = None,
                 microphone: Any = None, voice_lock: Any = None) -> None:
        self.microphone = microphone or Microphone()
        self.recorder = recorder or Recorder(self.microphone.chunks, gate=SpeechGate(), turn=TurnJudge())
        self.transcriber = transcriber or Transcriber()
        self.speaker = speaker or Speaker()
        self.voice_lock = voice_lock if voice_lock is not None else default_voice_lock()
        self.events: queue.Queue[tuple[str, str]] = queue.Queue()
        self.stop_event = threading.Event()
        self.last_spoken = ""  # what Kairo said last, to recognize its own echo
        self._said_while_thinking = ""  # "Let me check..." before the answer: its echo is Kairo's too
        self._turn = 0                  # which turn is being recorded: late live words of an old turn are dropped
        self._writing_live = threading.Lock()
        if hasattr(self.recorder, "on_speech"):
            self.recorder.on_speech = self._live_words

    @property
    def level(self) -> float:
        """Live mic loudness, for the orb animation."""
        return getattr(self.recorder, "level", 0.0)

    def prepare(self) -> None:
        """Load the model in the background, so the first question is fast."""
        self._start(self._prepare_worker)

    def listen(self, keep_mic_open: bool = False) -> None:
        """Record one question. A call passes keep_mic_open=True; Voice mode closes the mic after."""
        self.stop_event.clear()
        self._start(self._listen_worker, keep_mic_open)

    def hear(self, audio: np.ndarray, keep: Callable[[str], str] = lambda text: text) -> None:
        """A turn whose sound Kairo already has (what you said with "Wake up Kairo", D-45): write it with this
        session's Whisper, keep only what `keep` returns (the words after the phrase), and report it like a turn."""
        self.stop_event.clear()
        self._start(self._hear_worker, audio, keep)

    def answer(self, text: str) -> None:
        """Call mode (D-63): say the answer. The call is already listening (it never stops while Kairo works), and
        that listening knows when Kairo talks: its echo is not you, and talking over it stops it."""
        self.last_spoken = f"{self._said_while_thinking} {speakable(text)}".strip()
        self._said_while_thinking = ""
        self._start(self._say_worker, text)

    def speak_then_listen(self, text: str) -> None:
        """Call mode: speak the answer while listening; talking over Kairo interrupts it."""
        self.stop_event.clear()
        self.last_spoken = f"{self._said_while_thinking} {speakable(text)}".strip()
        self._said_while_thinking = ""
        self._start(self._speak_then_listen_worker, text)

    def answered(self, text: str) -> None:
        """Call mode: the answer was already said while Claude wrote it (say_stream, D-69). Nothing more is said;
        Kairo only remembers its words, so the mic hearing them back is never taken for me."""
        self.last_spoken = self._said_while_thinking or speakable(text)
        self._said_while_thinking = ""

    def say(self, text: str, filler: bool = False) -> None:
        """Say something short ("Let me check...", or a filler like "One moment") without listening.
        It waits for what Kairo is already saying; a filler gives way to the next real words."""
        self._remember_said(text)
        self._start(self._say_worker, text, filler)

    def say_stream(self) -> Utterance:
        """Start saying words that are still being written (D-69): add() each sentence, end() when done. Said in
        order with everything else Kairo says, and each sentence counts as Kairo's own words for the echo check."""
        utterance = Utterance(on_add=self._remember_said)
        self._start(self._say_worker, utterance)
        return utterance

    def _remember_said(self, text: str) -> None:
        self._said_while_thinking = f"{self._said_while_thinking} {speakable(text)}".strip()

    def interrupt(self) -> None:
        """Stop speaking, but keep listening."""
        self.speaker.stop()

    def stop_listening(self) -> None:
        """Turn the mic off (mute), but let Kairo finish what it is saying."""
        self.stop_event.set()
        self.microphone.close()

    def stop(self) -> None:
        """Stop recording and speaking right now, and turn the mic off."""
        self.stop_event.set()
        self.microphone.close()
        self.speaker.stop()

    def _prepare_worker(self) -> None:
        try:
            self.events.put(("status", "loading"))
            self.transcriber.load()
            if hasattr(self.speaker, "load"):
                self.speaker.load()  # Kokoro too (D-68), so the first answer is not 3 s late
            self.events.put(("status", "ready"))
        except VoiceError as error:
            self.events.put(("error", str(error)))

    def _listen_worker(self, keep_mic_open: bool = False) -> None:
        self.events.put(("status", "listening"))
        if keep_mic_open:  # a call: Kairo may start talking while you are heard (D-63), so watch its voice
            self._record_and_transcribe(playback=getattr(self.speaker, "playback", None),
                                        on_barge_in=getattr(self.speaker, "stop", None), keep_mic_open=True)
        else:
            self._record_and_transcribe()

    def _hear_worker(self, audio: np.ndarray, keep: Callable[[str], str]) -> None:
        self.events.put(("status", "transcribing"))
        try:
            text = keep(clean_transcript(self.transcriber.transcribe(audio)))
        except VoiceError as error:
            self.events.put(("error", str(error)))
            return
        if not self.stop_event.is_set():  # hung up meanwhile: nothing more to say
            self.events.put(("heard", text) if text else ("nothing", ""))

    def _say_worker(self, text: str | Utterance, filler: bool = False) -> None:
        try:
            self.speaker.speak(text, filler=filler)
        except VoiceError as error:
            self.events.put(("error", str(error)))

    def _speak_then_listen_worker(self, text: str) -> None:
        self.events.put(("status", "speaking"))

        def talk() -> None:
            self._say_worker(text)
            if not self.stop_event.is_set():
                self.events.put(("status", "listening"))

        self._start(talk)
        self._record_and_transcribe(playback=getattr(self.speaker, "playback", None),
                                    on_barge_in=self.speaker.stop,  # you started talking: Kairo goes quiet
                                    keep_mic_open=True)

    def _live_words(self, audio: np.ndarray) -> None:
        """Called by the recorder while you talk: write the words so far in the background, at most one at a time
        (if one is still being written, this one is skipped), and report them unless the turn ended meanwhile."""
        if not self._writing_live.acquire(blocking=False):
            return
        turn = self._turn

        def write() -> None:
            try:
                words = clean_transcript(self.transcriber.quick(audio)) if hasattr(self.transcriber, "quick") else ""
                if words and self._not_me(audio):  # another voice's live words are never shown or acted on (D-66)
                    return
                if words and turn == self._turn and not self.stop_event.is_set():
                    self.events.put(("partial", words))
            except Exception as error:  # noqa: BLE001 - a draft is never worth breaking the call for
                log_event("voice", live_words="skipped", reason=type(error).__name__)
            finally:
                self._writing_live.release()

        self._start(write)

    def _record_and_transcribe(self, playback: Any = None, on_barge_in: Callable[[], None] | None = None,
                               keep_mic_open: bool = False) -> None:
        try:
            try:
                audio = self._record(playback, on_barge_in, keep_mic_open)
            finally:
                self._turn += 1  # the turn is over: its live words are old now
            if not keep_mic_open:
                self.microphone.close()
            if audio is None or self.stop_event.is_set():
                self._report("nothing")
                return
            self.events.put(("status", "transcribing"))
            text = clean_transcript(self.transcriber.transcribe(audio))
            turn = getattr(self.recorder, "last_turn", None)
            if isinstance(turn, dict):  # for the log: how long you spoke, how long Whisper took, which language
                turn.update(heard_ms=getattr(self.transcriber, "last_ms", 0), seconds=round(len(audio) / SAMPLE_RATE, 1),
                            language=getattr(self.transcriber, "language", ""),
                            model=getattr(self.transcriber, "model_name", ""),
                            device=getattr(self.transcriber, "device", ""),
                            echo_cancel=getattr(self.microphone, "echo_cancelling", False))
            if text and is_echo(text, f"{self.last_spoken} {self._said_while_thinking}"):
                self._report("echo")  # the mic heard Kairo's own words: never send them as a question
            elif text:
                self._report(self._who(audio, text), text)
            else:
                self._report("nothing")
        except VoiceError as error:
            self.microphone.close()
            self.events.put(("error", str(error)))

    def _record(self, playback: Any, on_barge_in: Callable[[], None] | None, keep_mic_open: bool) -> Any:
        """One turn's sound. In a call, a mic that stopped (Windows reset its sound 4 minutes into a call,
        2026-12-02) is opened again, up to MIC_RETRIES times, before the call gives up and says so."""
        for attempt in range(MIC_RETRIES + 1):
            try:
                return self.recorder.record_until_silence(self.stop_event, playback, on_barge_in)
            except VoiceError as error:
                if not keep_mic_open or attempt == MIC_RETRIES or self.stop_event.is_set():
                    raise
                self.microphone.close()
                log_event("voice", mic="opened again", reason=str(error))
                if self.stop_event.wait(MIC_RETRY_SECONDS):  # hung up meanwhile
                    return None
        return None

    def _who(self, audio: np.ndarray, text: str) -> str:
        """Who said it (the voice lock, D-66): "heard" = me (or no voiceprint yet: no lock, as before);
        "someone" = another person in the room, who may only stop or cancel; "speakers" = a video on the laptop's
        own speakers said it (only checked for short sentences, the only ones another voice may use)."""
        lock = self.voice_lock
        try:
            mine = lock.is_me(audio) if lock is not None else None
        except Exception as error:  # noqa: BLE001 - no model: say so, and never take an unchecked voice as mine
            self.events.put(("error", f"The voice lock could not check this voice ({error})."))
            return "unchecked"
        if mine is None or mine:
            return "heard"
        if len(text.split()) > SHORT_PHRASE_WORDS:
            return "someone"
        played = getattr(self.microphone, "played", None)
        if played is not None and from_the_speakers(text, played(len(audio) / SAMPLE_RATE + PLAYED_SLACK_SECONDS),
                                                    self.transcriber.transcribe):
            return "speakers"
        return "someone"

    def _not_me(self, audio: np.ndarray) -> bool:
        """Live words: True when the voice lock is sure this is not my voice."""
        try:
            return self.voice_lock is not None and self.voice_lock.is_me(audio) is False
        except Exception:  # noqa: BLE001 - cannot check: not shown (the final sentence says why)
            return True

    def _report(self, result: str, text: str = "") -> None:
        """Tell the chat what happened, and log a line when it helps tune the call (numbers only, never words)."""
        self.events.put((result, text) if result in ("heard", "someone") else ("nothing", ""))
        turn = getattr(self.recorder, "last_turn", {})
        if result != "nothing" or turn.get("kairo_talked"):
            log_event("voice", result=result, **turn)

    @staticmethod
    def _start(target: Callable[..., Any], *args: Any) -> None:
        threading.Thread(target=target, args=args, daemon=True).start()


def main() -> None:
    """`--download`: get the models once. `--test`: say something and see the text. `--enroll`: make my voiceprint
    for the voice lock (D-66). `--forget-voice`: delete it."""
    if "--download" in sys.argv:
        _download()
    elif "--enroll" in sys.argv:
        _enroll()
    elif "--forget-voice" in sys.argv:
        print("Your voiceprint was deleted." if VoiceLock().forget() else "There was no voiceprint.")
    elif "--test" in sys.argv:
        _test()


def _download() -> None:
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")  # the newer "xet" download stalled at 0 MB here
    from faster_whisper.utils import download_model
    from huggingface_hub import hf_hub_download

    from interfaces import kokoro
    from interfaces.voice_lock import model_path

    for name in ("large-v3-turbo", CPU_MODEL):
        print(f"Downloading {name} from Hugging Face (one time)...")
        print("Saved to:", download_model(name))
    print("Downloading Smart Turn (8 MB, hears when you finished a sentence, D-63)...")
    print("Saved to:", hf_hub_download(TURN_MODEL_REPO, TURN_MODEL_FILE))
    print("Downloading the voice lock's model (28 MB, knows your voice, D-66)...")
    print("Saved to:", model_path(download=True))
    print("Downloading Kairo's natural voice (Kokoro, 350 MB, D-68)...")
    files = kokoro.model_files(download=True) or {}
    print("Saved to:", Path(files.get("model.onnx", "")).parent)
    if not _cached_model(HINGLISH):
        print("Making the Hinglish model (one time, ~1.6 GB download and a few minutes, D-66)...")
        print("Saved to:", convert_hinglish())


def _test() -> None:
    transcriber = Transcriber()
    transcriber.load()
    lock = default_voice_lock()
    print(f"{transcriber.model_name} loaded on the {transcriber.device}. Say something...")
    microphone = Microphone()
    try:
        recorder = Recorder(microphone.chunks, gate=SpeechGate(), turn=TurnJudge())
        audio = recorder.record_until_silence(threading.Event())
        echo_cancel = "on" if microphone.echo_cancelling else "off (see the activity log for why)"
    finally:
        microphone.close()
    text = "(nothing)" if audio is None else clean_transcript(transcriber.transcribe(audio))
    ended = recorder.last_turn.get("ended_by", "the quiet")
    print(f"Heard ({transcriber.language}, {transcriber.last_ms} ms, echo cancel {echo_cancel}, "
          f"ended by {ended}):", text)
    if audio is not None and lock is not None and lock.enrolled:
        print(f"Voice lock: {'you' if lock.is_me(audio) else 'NOT you'} (match {lock.similarity(audio):.2f})")


def _enroll() -> None:
    """Read the sentences aloud; Kairo makes my voiceprint from them, then lets me test it."""
    from interfaces.voice_lock import ENROLL_SENTENCES, VoiceLockError

    lock = VoiceLock()
    print("The voice lock learns your voice from 5 sentences. Read each one in your normal voice, in a quiet room.\n")
    sentences = [_record_one(f"{number}/{len(ENROLL_SENTENCES)}  Read:  {sentence}")
                 for number, sentence in enumerate(ENROLL_SENTENCES, start=1)]
    try:
        fits = lock.enroll([sound for sound in sentences if sound is not None])
    except VoiceLockError as error:
        print(f"\nNot saved: {error}")
        return
    print(f"\nSaved. Each sentence fits your voiceprint: {', '.join(f'{fit:.2f}' for fit in fits)}")
    print("Now test it: say anything (3 times). Ask someone else to try too.")
    for _ in range(3):
        sound = _record_one("Say something...")
        if sound is not None:
            print(f"   {'You' if lock.is_me(sound) else 'NOT you'} (match {lock.similarity(sound):.2f})")


def _record_one(prompt: str) -> np.ndarray | None:
    print(prompt)
    microphone = Microphone()
    try:
        return Recorder(microphone.chunks, gate=SpeechGate(), turn=TurnJudge()).record_until_silence(threading.Event())
    finally:
        microphone.close()


if __name__ == "__main__":
    main()
