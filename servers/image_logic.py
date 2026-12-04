"""Pictures for the brain: shrink, read the words here, cover secrets, remove hidden data (D-29).

Layer 1 (plain functions). No MCP here. files_server's view_image uses it now, and the screen
tool (Phase 10) will too, so every picture that leaves the laptop takes the same steps:
1. Open it and turn it upright (phone photos store "turn me" in their EXIF data).
2. Read its words ON THIS LAPTOP with Windows' built-in OCR, at up to OCR_MAX_SIDE pixels:
   sharper than what is sent, so Kairo always sees at least as much as the brain will.
3. Shrink it to at most MAX_SIDE pixels on the long side: enough for the brain, fewer tokens.
4. Cover every word that looks like a secret with a solid black box (secret_text.py).
5. Save only the pixels as a brand-new JPEG: GPS position, camera and comments stay behind.
If the words cannot be read (no Windows OCR), the picture is NOT sent: Kairo fails closed.
Tests: F-IMG in TEST_CASES.md.
"""

import asyncio
import io
import math
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from servers.secret_text import HIDDEN, secret_spans

try:  # Windows' own text recognition, through pywinrt. If it is missing, pictures are refused.
    from winrt.windows.graphics.imaging import (
        BitmapAlphaMode,
        BitmapPixelFormat,
        SoftwareBitmap,
    )
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter
    HAVE_WINDOWS_OCR = True
except ImportError:
    HAVE_WINDOWS_OCR = False

# Claude looks at pictures up to 1568 px without shrinking them itself, for about 1,600 tokens.
# Newer models take up to 2576 px, but that costs about 3x more of my Pro plan per picture.
MAX_SIDE = 1568
OCR_MAX_SIDE = 4000
JPEG_QUALITY = 85
# Bigger pictures are refused before decoding: a small file can unpack to gigabytes ("image bomb").
MAX_MEGAPIXELS = 80
IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff")
COVER_PADDING = 3  # extra pixels around each covered word, so no edge of a letter shows

# A word that looks like a key even when no pattern knows it (OCR may misread "sk-" as "sk—"):
# 24+ characters with at least one letter and one digit, and none of . : \ (which web
# addresses, file paths and emails have, and keys almost never do).
KEY_LIKE_WORD = re.compile(r"(?=\S*[A-Za-z])(?=\S*[0-9])[^\s.:\\]{24,}")

NO_OCR = ("Kairo cannot check this picture for secrets ({why}), so it was not sent. "
          "Windows needs an OCR language: Settings > Time & language > Language & region.")


class ImageToolError(ValueError):
    """An expected problem with a picture. The message is written for the model."""


@dataclass(frozen=True)
class Word:
    """One word OCR found, and its box in pixels: (left, top, right, bottom)."""

    text: str
    box: tuple[int, int, int, int]


# Reads the words of a picture, line by line. Windows OCR in real use; tests give a fake.
ReadWords = Callable[[Image.Image], list[list[Word]]]


@dataclass(frozen=True)
class BrainImage:
    """A picture ready to leave the laptop, and what Kairo found in it."""

    jpeg: bytes
    width: int
    height: int
    original_width: int
    original_height: int
    text: str             # the words read on this laptop, secrets replaced by HIDDEN
    secrets_covered: int  # how many words got a black box
    frames: int           # an animated GIF has several; only the first is sent


def prepare_for_brain(path: Path, read_words: ReadWords | None = None) -> BrainImage:
    """Every step from the top of this file, in order. Raises ImageToolError with a clear message."""
    _require_image_type(path)
    picture, frames = open_upright(path)
    original_width, original_height = picture.size
    sharp = _shrunk(picture, OCR_MAX_SIDE)
    lines = (read_words or windows_ocr)(sharp)
    covered = secret_words(lines)
    sent = _shrunk(picture, MAX_SIDE)
    cover_words(sent, covered, scale=sent.width / sharp.width)
    return BrainImage(jpeg=to_jpeg(sent), width=sent.width, height=sent.height,
                      original_width=original_width, original_height=original_height,
                      text=words_text(lines, covered), secrets_covered=len(covered), frames=frames)


def open_upright(path: Path) -> tuple[Image.Image, int]:
    """The picture as plain RGB, turned the way the camera was held, and how many frames it has."""
    try:
        with Image.open(path) as picture:
            _require_few_enough_pixels(picture, path.name)
            frames = getattr(picture, "n_frames", 1)
            upright = ImageOps.exif_transpose(picture)  # always a new, fully loaded copy (the first frame)
    except ImageToolError:
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise ImageToolError(f"Could not open the picture {path.name}: {error}") from error
    return _on_white(upright), frames


def windows_ocr(picture: Image.Image) -> list[list[Word]]:
    """The words in a picture, line by line, read by Windows' built-in OCR on this laptop."""
    if not HAVE_WINDOWS_OCR:
        raise ImageToolError(NO_OCR.format(why="the Windows OCR package is missing"))
    # pyright cannot follow the HAVE_WINDOWS_OCR flag: past the check above, the winrt names exist.
    engine = OcrEngine.try_create_from_user_profile_languages()  # pyright: ignore[reportPossiblyUnboundVariable]
    if engine is None:
        raise ImageToolError(NO_OCR.format(why="no OCR language is installed"))
    try:
        # Windows answers asynchronously. A separate thread with its own event loop works
        # everywhere, also inside the MCP server, which already runs an event loop.
        with ThreadPoolExecutor(max_workers=1) as worker:
            result = worker.submit(asyncio.run, _recognize(engine, _windows_bitmap(picture))).result()
    except OSError as error:
        raise ImageToolError(NO_OCR.format(why=f"Windows OCR failed: {error}")) from error
    return [[Word(word.text, _box(word.bounding_rect)) for word in line.words] for line in result.lines]


def secret_words(lines: list[list[Word]]) -> list[Word]:
    """The words to cover: every word that is part of a secret (secret_text.py), or looks like a key.

    The lines are joined into one text first, so a secret over several lines (a private key)
    or split into several words ("password" ":" "hunter2") is still found.
    """
    text, places = _joined(lines)
    spans = secret_spans(text)
    return [word for word, (start, end) in places
            if KEY_LIKE_WORD.fullmatch(word.text)
            or any(start < span_end and span_start < end for span_start, span_end in spans)]


def cover_words(picture: Image.Image, words: list[Word], scale: float = 1.0) -> None:
    """Paint a solid black box over each word. Solid, not blurred: blurred text can sometimes be read back.

    scale: OCR read a sharper copy, so its boxes are made smaller to fit the picture that is sent.
    """
    draw = ImageDraw.Draw(picture)
    for word in words:
        left, top, right, bottom = word.box
        draw.rectangle((math.floor(left * scale) - COVER_PADDING, math.floor(top * scale) - COVER_PADDING,
                        math.ceil(right * scale) + COVER_PADDING, math.ceil(bottom * scale) + COVER_PADDING),
                       fill="black")


def words_text(lines: list[list[Word]], covered: list[Word]) -> str:
    """The words read on this laptop, as lines of text, with every covered word replaced by HIDDEN."""
    hidden = set(covered)
    return "\n".join(" ".join(HIDDEN if word in hidden else word.text for word in line) for line in lines)


def to_jpeg(picture: Image.Image) -> bytes:
    """A brand-new JPEG made from the pixels only. Nothing else from the original file is copied:
    no EXIF (GPS position, camera, date), no comments, no colour profile."""
    pixels_only = Image.frombytes("RGB", picture.size, picture.tobytes())
    buffer = io.BytesIO()
    pixels_only.save(buffer, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return buffer.getvalue()


# ---------- Helpers ----------


def _require_image_type(path: Path) -> None:
    """Refuse a file type Kairo cannot look at, with the list of types it can."""
    if path.suffix.lower() not in IMAGE_TYPES:
        raise ImageToolError(f"{path.name} is not a picture Kairo can look at. "
                             f"It can look at these types: {', '.join(IMAGE_TYPES)}.")


def _require_few_enough_pixels(picture: Image.Image, name: str) -> None:
    """Refuse a picture with too many pixels. Only the header has been read so far, not the pixels."""
    megapixels = picture.width * picture.height / 1_000_000
    if megapixels > MAX_MEGAPIXELS:
        raise ImageToolError(f"{name} has {megapixels:.0f} million pixels (the limit is {MAX_MEGAPIXELS}), "
                             "so Kairo does not open it.")


def _on_white(picture: Image.Image) -> Image.Image:
    """Plain RGB. See-through parts become white, not black (many PNGs have a see-through background)."""
    if picture.mode in ("RGBA", "LA", "PA") or "transparency" in picture.info:
        see_through = picture.convert("RGBA")
        white = Image.new("RGB", see_through.size, "white")
        white.paste(see_through, mask=see_through.getchannel("A"))
        return white
    return picture.convert("RGB")


def _shrunk(picture: Image.Image, max_side: int) -> Image.Image:
    """A copy at most max_side pixels on its long side, same shape. Never made bigger."""
    copy = picture.copy()
    copy.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return copy


def _windows_bitmap(picture: Image.Image) -> Any:
    """The picture in the format Windows OCR reads (a SoftwareBitmap of RGBA pixels).
    Only called by windows_ocr(), after its HAVE_WINDOWS_OCR check, so the winrt names exist."""
    rgba = picture.convert("RGBA")
    writer = DataWriter()  # pyright: ignore[reportPossiblyUnboundVariable]
    writer.write_bytes(rgba.tobytes())
    bitmap = SoftwareBitmap(  # pyright: ignore[reportPossiblyUnboundVariable]
        BitmapPixelFormat.RGBA8, rgba.width, rgba.height,  # pyright: ignore[reportPossiblyUnboundVariable]
        BitmapAlphaMode.STRAIGHT)  # pyright: ignore[reportPossiblyUnboundVariable]
    bitmap.copy_from_buffer(writer.detach_buffer())
    return bitmap


async def _recognize(engine: Any, bitmap: Any) -> Any:
    """Wait for Windows OCR to read the bitmap."""
    return await engine.recognize_async(bitmap)


def _box(rect: Any) -> tuple[int, int, int, int]:
    """Windows gives x, y, width and height as decimals. Kairo uses whole pixels: left, top, right, bottom."""
    return (math.floor(rect.x), math.floor(rect.y), math.ceil(rect.x + rect.width), math.ceil(rect.y + rect.height))


def _joined(lines: list[list[Word]]) -> tuple[str, list[tuple[Word, tuple[int, int]]]]:
    """All words as one text (a space between words, a new line after each line), and where each word sits."""
    text = ""
    places: list[tuple[Word, tuple[int, int]]] = []
    for line in lines:
        for word in line:
            if text and not text.endswith("\n"):
                text += " "
            places.append((word, (len(text), len(text) + len(word.text))))
            text += word.text
        text += "\n"
    return text, places
