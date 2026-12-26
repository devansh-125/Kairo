"""Kairo's natural voice (D-68): Kokoro-82M, an open voice model (Apache 2.0), made on this laptop.

Layer 5 (interface). sherpa-onnx (the library the voice lock already uses, in its NVIDIA build) runs the model on
the NVIDIA GPU, or on the CPU when there is none; nothing leaves the laptop. The model's files are downloaded once with `uv run python -m interfaces.voice --download`, at a pinned
version, and kept in the Hugging Face cache. interfaces/pronounce.py turns each sentence into Kokoro's sound
symbols first, then this module makes the sound. The Speaker in voice.py plays it; without the model, or with
VOICE = "windows" in config.py, the Speaker keeps Windows' voice.
Tests: NV-11 to NV-16 in TEST_CASES.md.
"""

import ctypes
import threading
from typing import Any

import numpy as np

from agent.activity_log import log_event
from interfaces.pronounce import Espeak, Pronouncer

REPO = "csukuangfj/kokoro-multi-lang-v1_0"  # Kokoro v1.0 in sherpa-onnx's format, by sherpa-onnx's own author
REVISION = "8da34122463e59320677a45b8b86ff182ba07c82"  # this exact version: a changed file is never used unseen
FILES = ("model.onnx", "voices.bin", "tokens.txt", "lexicon-us-en.txt")
WINDOWS = "windows"   # VOICE = "windows": Windows' own voice, as before D-68
# On the GPU a sentence takes about a third of its own length, steadily. On this laptop's CPU it swung from 3x
# faster to 3x SLOWER than real time, because the CPU and memory are shared with everything else (DEVLOG).
CUDA_FILES = ("cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll", "cufft64_11.dll", "cudnn64_9.dll")
THREADS = {"cuda": 2, "cpu": 4}  # CPU cores for one sentence (on the GPU, only for the small parts around it)
SPEED = 1.0
# Kokoro's voices and their number inside the model (from the model's own list). a = American, b = British,
# f = woman, m = man; h = Hindi.
VOICES = {
    "af_alloy": 0, "af_aoede": 1, "af_bella": 2, "af_heart": 3, "af_jessica": 4, "af_kore": 5, "af_nicole": 6,
    "af_nova": 7, "af_river": 8, "af_sarah": 9, "af_sky": 10, "am_adam": 11, "am_echo": 12, "am_eric": 13,
    "am_fenrir": 14, "am_liam": 15, "am_michael": 16, "am_onyx": 17, "am_puck": 18, "bf_alice": 20,
    "bf_emma": 21, "bf_isabella": 22, "bf_lily": 23, "bm_daniel": 24, "bm_fable": 25, "bm_george": 26,
    "bm_lewis": 27, "hf_alpha": 31, "hf_beta": 32, "hm_omega": 33, "hm_psi": 34,
}
MISSING = "Kairo's natural voice is not downloaded yet: run  uv run python -m interfaces.voice --download"


class KokoroError(RuntimeError):
    """The natural voice cannot be used, with a clear reason."""


def model_files(download: bool = False, fetch: Any = None) -> dict[str, str] | None:
    """The model's files from the local cache (None if any is missing). download=True fetches them (--download).
    `fetch` is for tests (default: huggingface_hub's hf_hub_download)."""
    if fetch is None:
        from huggingface_hub import hf_hub_download

        fetch = hf_hub_download
    try:
        return {name: fetch(REPO, name, revision=REVISION, local_files_only=not download) for name in FILES}
    except Exception:
        if download:
            raise
        return None


def read_words(path: str) -> dict[str, str]:
    """Kokoro's word list: "open ˈ O p ᵊ n" -> {"open": "ˈOpᵊn"}. The first line for a word wins."""
    words: dict[str, str] = {}
    with open(path, encoding="utf-8") as file:
        for line in file:
            word, *sounds = line.split()
            words.setdefault(word, "".join(sounds))
    return words


def read_symbols(path: str) -> set[str]:
    """The sound symbols Kokoro knows (tokens.txt: "<symbol> <number>" per line; the space is a symbol too)."""
    with open(path, encoding="utf-8") as file:
        return {line.rstrip("\n").rsplit(" ", 1)[0] for line in file if line.strip()}


def provider() -> str:
    """"cuda" when Kokoro can run on the NVIDIA GPU: a GPU is there and every NVIDIA file it needs loads (the
    nvidia-* packages, the same ones Whisper uses). Otherwise "cpu". Checked first, because sherpa-onnx itself would
    fail deep inside, not with a clear error."""
    try:
        from interfaces.voice import use_nvidia_runtime

        use_nvidia_runtime()
        import ctranslate2

        if ctranslate2.get_cuda_device_count() == 0:
            return "cpu"
        for name in CUDA_FILES:
            ctypes.WinDLL(name)
        return "cuda"
    except (OSError, ImportError, AttributeError, RuntimeError):
        return "cpu"


def _open_engine(files: dict[str, str], device: str) -> Any:
    """Load Kokoro into sherpa-onnx (3 to 6 s) on "cuda" or "cpu". Tests never call this (conftest.py)."""
    import sherpa_onnx

    kokoro = sherpa_onnx.OfflineTtsKokoroModelConfig(
        model=files["model.onnx"], voices=files["voices.bin"], tokens=files["tokens.txt"],
        lexicon=files["lexicon-us-en.txt"], data_dir="", lang="en-us")
    model = sherpa_onnx.OfflineTtsModelConfig(kokoro=kokoro, num_threads=THREADS[device], provider=device)
    return sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=model, max_num_sentences=1))


class KokoroVoice:
    """One Kokoro voice. pieces() turns an answer into pieces of sound symbols; sound() makes one piece's sound.

    `engine`, `pronouncer` and `symbols` are for tests; the real ones load on first use (or load(), in the background
    when a call starts).
    """

    def __init__(self, name: str = "af_heart", files: dict[str, str] | None = None, engine: Any = None,
                 pronouncer: Pronouncer | None = None, symbols: set[str] | None = None) -> None:
        if name not in VOICES:
            raise KokoroError(f"There is no Kokoro voice {name!r}. VOICE in config.py can be one of: "
                              f"{', '.join(VOICES)} (or {WINDOWS!r}).")
        self.name = name
        self.files = files
        self.device = "cpu" if engine is not None else ""  # "cuda" or "cpu", known once loaded
        self._engine = engine
        self._pronouncer = pronouncer
        self._symbols = symbols
        self._loading = threading.Lock()
        self._making = threading.Lock()  # one sound at a time: the engine is not made for two threads

    def load(self) -> None:
        """Load the model, the word list and espeak once; a second caller waits for the first."""
        with self._loading:
            if self._engine is not None and self._pronouncer is not None and self._symbols is not None:
                return
            if self.files is None:
                raise KokoroError(MISSING)
            if self._symbols is None:
                self._symbols = read_symbols(self.files["tokens.txt"])
            if self._pronouncer is None:
                espeak = Espeak()
                espeak("kairo")  # wake espeak now, not in the middle of an answer
                self._pronouncer = Pronouncer(read_words(self.files["lexicon-us-en.txt"]), espeak)
            if self._engine is None:
                self.device = provider()
                self._engine = _open_engine(self.files, self.device)
                self._make("ˈO.")  # the first sound is slower (on the GPU: seconds): make a short one now, never played
            log_event("voice", natural_voice=self.name, device=self.device)

    def pieces(self, text: str) -> list[str]:
        """The answer as pieces of Kokoro's symbols, one per sentence."""
        self.load()
        assert self._pronouncer is not None
        return self._pronouncer.pieces(text)

    def sound(self, piece: str) -> tuple[np.ndarray, int]:
        """One piece's sound: numbers between -1 and 1, and the sample rate (24,000 a second)."""
        self.load()
        return self._make(piece)

    def _make(self, piece: str) -> tuple[np.ndarray, int]:
        import sherpa_onnx

        assert self._engine is not None and self._symbols is not None
        config = sherpa_onnx.GenerationConfig()
        config.sid = VOICES[self.name]
        config.speed = SPEED
        config.tokens = [[symbol for symbol in piece if symbol in self._symbols]]  # unknown symbols are left out
        with self._making:
            audio = self._engine.generate("", config)  # "" = no text: the symbols are given
        return np.asarray(audio.samples, dtype=np.float32), int(audio.sample_rate)


def natural_voice(name: str | None = None) -> KokoroVoice | None:
    """The voice VOICE in config.py names, or None for Windows' voice ("windows", or the model is not downloaded)."""
    if name is None:
        from config import VOICE

        name = VOICE
    if name == WINDOWS:
        return None
    if name not in VOICES:
        raise KokoroError(f"There is no Kokoro voice {name!r}. VOICE in config.py can be one of: "
                          f"{', '.join(VOICES)} (or {WINDOWS!r}).")
    files = model_files()
    if files is None:
        log_event("voice", natural_voice="missing", fix="uv run python -m interfaces.voice --download")
        return None
    return KokoroVoice(name, files)
