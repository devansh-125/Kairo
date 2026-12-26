"""The voice lock (D-66): Kairo does what MY voice asks. Anyone in the room may still stop it, but a voice from the
laptop's own speakers (a YouTube video) never counts.

Layer 5 (interface, part of Kairo's ears). A plain module, used by voice.py (calls, Voice questions) and wake.py
("Wake up Kairo", "Kairo stop"):
- My voiceprint: 192 numbers that describe how my voice sounds, made ONCE from a few sentences I read
  (`uv run python -m interfaces.voice --enroll`). The numbers come from CAM++ (3D-Speaker, trained on Chinese and
  English speakers; run by sherpa-onnx, both Apache 2.0): a 28 MB model on the laptop's CPU, ~50 ms a sentence.
  Kept in %LOCALAPPDATA%\\Kairo\\voiceprint.npy (outside the repo; Kairo's tools can never open AppData). Never
  sent anywhere, never logged. `--forget-voice` deletes it. No voiceprint = no lock: every voice counts, as before.
- is_me(sound): the sentence's own 192 numbers, compared with the voiceprint (cosine similarity, 1.0 = the same).
- from_the_speakers(): the mic heard a short "Kairo stop" or "no" in a voice that is not mine. Was it a real person
  or the speakers? Kairo writes down what the speakers played at that moment (it already hears them for the echo
  canceller, D-43) and compares the words. Same words = the video said it: ignored.
Tests: VL-01 to VL-16 in TEST_CASES.md.
"""

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from agent import journal

MODEL_REPO = "csukuangfj/speaker-embedding-models"
MODEL_FILE = "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"
MODEL_REVISION = "7829dca2f727a909e19d85983779c16db91a8f98"  # pinned: a changed file is never picked up silently
SAMPLE_RATE = 16_000

# How alike two sentences must sound to be the same person. On Windows' three voices (DEVLOG 2026-12-26) the same
# voice scored 0.70 or more and another voice 0.46 at most. A real mic is noisier, so the bar sits between.
SAME_VOICE = 0.55
SHORT_SAME_VOICE = 0.45   # a very short sentence ("no", "haan") gives fewer clues: a lower bar
SHORT_SECONDS = 1.0
MIN_SECONDS = 0.3         # shorter than this is not a voice (a click): never mine
ENROLL_SECONDS = 1.5      # each sentence I read for the voiceprint must be at least this long
ENROLL_AGREE = 0.6        # ...and sound like the others (else: too noisy, or someone else spoke)
SPEAKERS_QUIET = 0.003    # the speakers' sound below this loudness: nothing was playing
SPEAKER_WORDS_SHARED = 0.6  # 60% of the heard words also came out of the speakers = the speakers said it

# Read aloud once, in my normal voice: English, Hinglish and the words I say to Kairo most.
ENROLL_SENTENCES = (
    "Hey Kairo, open YouTube and play some music for me.",
    "Kairo, mere Downloads folder mein kaunsi files hain?",
    "What is the battery level on my laptop right now?",
    "Ab YouTube kholo aur wahan pe mera gaana chalao.",
    "Kairo stop. No, don't send it. Haan, theek hai.",
)


class VoiceLockError(ValueError):
    """An expected problem with the voiceprint. The message is written for me."""


def voiceprint_file() -> Path:
    return journal.data_dir() / "voiceprint.npy"


class VoiceLock:
    """My voiceprint and the model that makes one. The model loads the first time it is needed."""

    def __init__(self, extractor: Any = None, file: Path | None = None) -> None:
        self._extractor = extractor  # tests pass a fake
        self.file = file or voiceprint_file()
        self._print: np.ndarray | None = None

    @property
    def enrolled(self) -> bool:
        return self.file.exists()

    def similarity(self, sound: np.ndarray) -> float:
        """How much this sentence sounds like me: 1.0 the same, around 0 someone else."""
        return float(self.embedding(sound) @ self._voiceprint())

    def is_me(self, sound: np.ndarray) -> bool | None:
        """True: my voice. False: someone else (or not a voice). None: no voiceprint yet, so the lock is off."""
        if not self.enrolled:
            return None
        seconds = len(sound) / SAMPLE_RATE
        if seconds < MIN_SECONDS:
            return False
        return self.similarity(sound) >= (SHORT_SAME_VOICE if seconds < SHORT_SECONDS else SAME_VOICE)

    def enroll(self, sentences: list[np.ndarray]) -> list[float]:
        """Make and save my voiceprint from the sentences I read. Returns how well each one fits it.
        Refused when a sentence is too short or does not sound like the rest (noise, or another voice)."""
        if len(sentences) < 3:
            raise VoiceLockError("Read at least 3 sentences for the voiceprint.")
        if any(len(sound) / SAMPLE_RATE < ENROLL_SECONDS for sound in sentences):
            raise VoiceLockError(f"A sentence was shorter than {ENROLL_SECONDS:g} s. Read each one fully, then try again.")
        embeddings = [self.embedding(sound) for sound in sentences]
        voiceprint = _unit(np.mean(embeddings, axis=0))
        fits = [round(float(one @ voiceprint), 2) for one in embeddings]
        if min(fits) < ENROLL_AGREE:
            raise VoiceLockError("One sentence did not sound like the others (noise, or another voice?). "
                                 "Try again in a quiet room.")
        self.file.parent.mkdir(parents=True, exist_ok=True)
        np.save(self.file, voiceprint.astype(np.float32))
        self._print = voiceprint
        return fits

    def forget(self) -> bool:
        """Delete my voiceprint. True if there was one."""
        self._print = None
        if not self.enrolled:
            return False
        self.file.unlink()
        return True

    def embedding(self, sound: np.ndarray) -> np.ndarray:
        """The 192 numbers of one sentence, scaled to length 1."""
        extractor = self._model()
        stream = extractor.create_stream()
        stream.accept_waveform(SAMPLE_RATE, np.asarray(sound, dtype=np.float32))
        stream.input_finished()
        return _unit(np.asarray(extractor.compute(stream), dtype=np.float32))

    def _voiceprint(self) -> np.ndarray:
        if self._print is None:
            if not self.enrolled:
                raise VoiceLockError("There is no voiceprint yet: run  uv run python -m interfaces.voice --enroll")
            self._print = _unit(np.load(self.file))
        return self._print

    def _model(self) -> Any:
        if self._extractor is None:
            self._extractor = _open_model()
        return self._extractor


def from_the_speakers(heard: str, played: np.ndarray, write: Callable[[np.ndarray], str]) -> bool:
    """True if what the mic heard came out of the laptop's speakers (a video), not from a person in the room.
    `played`: what the speakers played meanwhile; `write`: Whisper. Nothing played = a person."""
    if played.size == 0 or float(np.sqrt(np.mean(np.square(played)))) < SPEAKERS_QUIET:
        return False
    heard_words = _words(heard)
    if not heard_words:
        return False
    said = set(_words(write(played)))
    return sum(word in said for word in heard_words) / len(heard_words) >= SPEAKER_WORDS_SHARED


def model_path(download: bool = False) -> str:
    """The speaker model's file, from the local cache ("" if missing). download=True fetches it (--download)."""
    from huggingface_hub import hf_hub_download

    try:
        return hf_hub_download(MODEL_REPO, MODEL_FILE, revision=MODEL_REVISION, local_files_only=not download)
    except Exception:  # noqa: BLE001 - not in the cache (huggingface_hub raises several kinds)
        return ""


def _open_model() -> Any:
    import sherpa_onnx

    path = model_path()
    if not path:
        raise VoiceLockError("The voice lock's model is not downloaded yet: run  uv run python -m interfaces.voice --download")
    return sherpa_onnx.SpeakerEmbeddingExtractor(sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=path, num_threads=2))


def _unit(vector: np.ndarray) -> np.ndarray:
    length = float(np.linalg.norm(vector))
    return vector / length if length else vector


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+|[\u0900-\u097f]+", text.lower())
