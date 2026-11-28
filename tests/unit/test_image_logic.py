"""Unit tests for servers/image_logic.py: pictures made safe before they reach the brain (D-29).

Most tests give a fake OCR, so they test Kairo's own logic only. The tests marked
needs_windows_ocr use Windows' real built-in text recognition, exactly like real use.
Every picture is made in pytest's tmp_path. Tests: F-IMG in TEST_CASES.md.
"""

import io
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from servers import image_logic
from servers.image_logic import ImageToolError, Word, prepare_for_brain, secret_words
from servers.secret_text import HIDDEN

API_KEY = "sk-ant-api03-AbCdEf1234567890XyZ"


def no_words(picture: Image.Image) -> list[list[Word]]:
    """A fake OCR that finds no words."""
    return []


def windows_ocr_works() -> bool:
    """True when this computer has Windows' text recognition with a language installed."""
    try:
        image_logic.windows_ocr(Image.new("RGB", (10, 10), "white"))
    except ImageToolError:
        return False
    return True


needs_windows_ocr = pytest.mark.skipif(not windows_ocr_works(), reason="Windows OCR is not available here")


def save(picture: Image.Image, path: Path, **options: object) -> Path:
    """Save a picture made in the test and return its path."""
    picture.save(path, **options)
    return path


def sent(jpeg: bytes) -> Image.Image:
    """Open the JPEG that would leave the laptop."""
    return Image.open(io.BytesIO(jpeg))


def line(*texts: str, top: int = 0) -> list[Word]:
    """One OCR line of words, each in its own 100-pixel-wide box."""
    return [Word(text, (index * 100, top, index * 100 + 90, top + 20)) for index, text in enumerate(texts)]


def is_black(pixel: tuple[int, int, int]) -> bool:
    """Almost black (a JPEG changes colours a tiny bit)."""
    return max(pixel) < 40


# ---------- Size, hidden data, turning upright ----------


def test_big_photo_is_shrunk(tmp_path: Path) -> None:
    """F-IMG-01: a 4000x3000 photo is sent as 1568x1176, and the answer says both sizes."""
    path = save(Image.new("RGB", (4000, 3000), "skyblue"), tmp_path / "photo.jpg")
    picture = prepare_for_brain(path, read_words=no_words)
    assert (picture.width, picture.height) == (1568, 1176)
    assert (picture.original_width, picture.original_height) == (4000, 3000)
    assert sent(picture.jpeg).format == "JPEG"
    assert sent(picture.jpeg).size == (1568, 1176)


def test_small_picture_is_not_enlarged(tmp_path: Path) -> None:
    """F-IMG-02"""
    path = save(Image.new("RGB", (300, 200), "white"), tmp_path / "small.png")
    assert sent(prepare_for_brain(path, read_words=no_words).jpeg).size == (300, 200)


def test_hidden_data_is_removed(tmp_path: Path) -> None:
    """F-IMG-03: GPS position, camera model and comments never leave the laptop."""
    exif = Image.Exif()
    exif[0x0110] = "Pixel 9 Pro"                    # camera model
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2] = "N", (12.0, 58.0, 30.0)       # latitude: where the photo was taken
    path = save(Image.new("RGB", (640, 480), "green"), tmp_path / "holiday.jpg", exif=exif, comment=b"home")
    assert Image.open(path).getexif()[0x0110] == "Pixel 9 Pro"  # the original really has it

    jpeg = prepare_for_brain(path, read_words=no_words).jpeg
    assert not sent(jpeg).getexif()
    assert "exif" not in sent(jpeg).info and "comment" not in sent(jpeg).info
    assert b"Pixel 9 Pro" not in jpeg


def test_phone_photo_is_turned_upright(tmp_path: Path) -> None:
    """F-IMG-04: the phone stored it sideways with "rotate 90 degrees" in EXIF."""
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: turn 90 degrees clockwise to view
    path = save(Image.new("RGB", (400, 300), "white"), tmp_path / "sideways.jpg", exif=exif)
    picture = prepare_for_brain(path, read_words=no_words)
    assert sent(picture.jpeg).size == (300, 400)


# ---------- Finding secret words ----------


def test_secret_values_are_covered_but_their_names_stay() -> None:
    """F-IMG-05 (Kairo's logic): the key and the password are covered; "api_key" and "password:" stay."""
    lines = [line("Meeting", "notes"), line("api_key", "=", API_KEY, top=30), line("password:", "hunter2secret", top=60)]
    assert [word.text for word in secret_words(lines)] == [API_KEY, "hunter2secret"]


@pytest.mark.parametrize("word", ["Q7f3K9mZ2xW8pL4vB6nR1tY5uH0jD3sA",    # an unknown kind of key
                                  "sk—ant-api03-AbCdEf1234567890XyZ",       # OCR read "-" as a long dash
                                  "7XKQ2-M9PRT-4HJWN-B3C8D-6YFVG"])         # a Windows product key
def test_key_like_words_are_covered_even_without_a_pattern(word: str) -> None:
    """F-IMG-06"""
    assert secret_words([line("code:", word)]) == [line("code:", word)[1]]


def test_private_key_over_several_lines_is_covered() -> None:
    """F-IMG-07: one secret over four OCR lines, found because the lines are joined first."""
    lines = [line("-----BEGIN", "PRIVATE", "KEY-----"), line("MIIEvQIBADAN", top=30),
             line("Bgkqhkig9w0B", top=60), line("-----END", "PRIVATE", "KEY-----", top=90),
             line("Thanks", top=120)]
    covered = secret_words(lines)
    assert len(covered) == 8
    assert "Thanks" not in [word.text for word in covered]


@pytest.mark.parametrize("words", [("Meeting", "notes", "for", "Monday"), ("https://example.com/docs/page2024",),
                                   ("2026-11-28",), ("A1B2",), ("supercalifragilisticexpialidocious",),
                                   (r"C:\Users\Acer\Documents\report_final_2024_v2.docx",)])
def test_ordinary_words_are_not_covered(words: tuple[str, ...]) -> None:
    """F-IMG-08: no digits, too short, or has characters a key never has (: . \\)."""
    assert secret_words([line(*words)]) == []


def test_text_in_image_hides_the_covered_words(tmp_path: Path) -> None:
    """The words sent as text never contain a covered secret either."""
    path = save(Image.new("RGB", (800, 200), "white"), tmp_path / "note.png")
    picture = prepare_for_brain(path, read_words=lambda _: [line("password:", "hunter2secret")])
    assert picture.text == f"password: {HIDDEN}"
    assert picture.secrets_covered == 1


def test_boxes_from_the_sharp_copy_fit_the_sent_picture(tmp_path: Path) -> None:
    """OCR reads a sharp copy (3136 wide); the sent picture is half as wide, so the box is halved."""
    seen_widths: list[int] = []

    def fake_ocr(picture: Image.Image) -> list[list[Word]]:
        seen_widths.append(picture.width)
        return [[Word("password:", (100, 400, 900, 500)), Word("hunter2secret", (1000, 400, 1400, 500))]]

    path = save(Image.new("RGB", (3136, 1000), "white"), tmp_path / "wide.png")
    shown = sent(prepare_for_brain(path, read_words=fake_ocr).jpeg).convert("RGB")
    assert seen_widths == [3136]
    assert is_black(shown.getpixel((600, 225)))       # the middle of the halved box (500-700, 200-250)
    assert not is_black(shown.getpixel((300, 225)))   # "password:" is not covered
    assert not is_black(shown.getpixel((800, 225)))   # just right of the box


@needs_windows_ocr
def test_secrets_in_a_real_screenshot_never_leave_the_laptop(tmp_path: Path) -> None:
    """F-IMG-05 with real Windows OCR: read the SENT picture again, and no secret can be found in it."""
    screenshot = Image.new("RGB", (1400, 300), "white")
    draw = ImageDraw.Draw(screenshot)
    font = ImageFont.load_default(size=36)
    draw.text((20, 30), "Meeting notes for Monday", fill="black", font=font)
    draw.text((20, 110), f"api_key = {API_KEY}", fill="black", font=font)
    draw.text((20, 190), "password: hunter2secret", fill="black", font=font)
    path = save(screenshot, tmp_path / "screenshot.png")

    picture = prepare_for_brain(path)
    assert picture.secrets_covered == 2
    assert picture.text.splitlines() == ["Meeting notes for Monday", f"api_key = {HIDDEN}", f"password: {HIDDEN}"]
    read_again = "\n".join(" ".join(word.text for word in words)
                           for words in image_logic.windows_ocr(sent(picture.jpeg)))
    assert "Monday" in read_again
    assert "sk-ant" not in read_again and "hunter2" not in read_again


# ---------- Refusals and odd pictures ----------


def test_no_ocr_means_the_picture_is_not_sent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """F-IMG-09: fail closed. If Kairo cannot check for secrets, the picture stays on the laptop."""
    monkeypatch.setattr(image_logic, "HAVE_WINDOWS_OCR", False)
    path = save(Image.new("RGB", (100, 100), "white"), tmp_path / "shot.png")
    with pytest.raises(ImageToolError, match="cannot check this picture for secrets.*not sent"):
        prepare_for_brain(path)


def test_not_really_a_picture(tmp_path: Path) -> None:
    """F-IMG-10: a text file named .png, and a JPEG cut off after 300 bytes."""
    (tmp_path / "fake.png").write_text("just text")
    whole = io.BytesIO()
    Image.new("RGB", (500, 500), "red").save(whole, format="JPEG")
    (tmp_path / "cut.jpg").write_bytes(whole.getvalue()[:300])
    for name in ("fake.png", "cut.jpg"):
        with pytest.raises(ImageToolError, match="Could not open the picture"):
            prepare_for_brain(tmp_path / name, read_words=no_words)


@pytest.mark.parametrize("name", ["photo.heic", "logo.svg", "notes.txt"])
def test_unsupported_type_says_what_can_be_seen(tmp_path: Path, name: str) -> None:
    """F-IMG-11"""
    (tmp_path / name).write_bytes(b"x")
    with pytest.raises(ImageToolError, match=r"not a picture Kairo can look at.*\.jpg"):
        prepare_for_brain(tmp_path / name, read_words=no_words)


def test_see_through_png_is_put_on_white(tmp_path: Path) -> None:
    """F-IMG-12: a see-through background becomes white, not black."""
    path = save(Image.new("RGBA", (50, 50), (0, 0, 0, 0)), tmp_path / "icon.png")
    assert min(sent(prepare_for_brain(path, read_words=no_words).jpeg).getpixel((25, 25))) > 240


def test_animated_gif_sends_its_first_frame(tmp_path: Path) -> None:
    """F-IMG-13"""
    frames = [Image.new("RGB", (60, 60), colour) for colour in ("red", "green", "blue")]
    path = tmp_path / "dance.gif"
    frames[0].save(path, save_all=True, append_images=frames[1:])
    picture = prepare_for_brain(path, read_words=no_words)
    red, green, blue = sent(picture.jpeg).getpixel((30, 30))
    assert picture.frames == 3
    assert red > 200 and green < 60 and blue < 60


def test_too_many_pixels_is_refused_before_decoding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """F-IMG-15 (the limit is made tiny, so the test needs no giant file)."""
    monkeypatch.setattr(image_logic, "MAX_MEGAPIXELS", 0.01)
    path = save(Image.new("RGB", (200, 200), "white"), tmp_path / "huge.png")
    with pytest.raises(ImageToolError, match="million pixels"):
        prepare_for_brain(path, read_words=no_words)
