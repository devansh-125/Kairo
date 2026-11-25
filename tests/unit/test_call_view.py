"""Unit tests for the call screen's plain helpers (no window)."""

from interfaces.call_view import blend, call_time, short_caption


def test_blend_mixes_colors() -> None:
    assert blend("#000000", "#ffffff", 0) == "#000000"
    assert blend("#000000", "#ffffff", 1) == "#ffffff"
    assert blend("#000000", "#ffffff", 0.5) == "#808080"


def test_call_time_looks_like_a_phone() -> None:
    assert call_time(7) == "0:07"
    assert call_time(102) == "1:42"
    assert call_time(725) == "12:05"


def test_long_captions_keep_the_end() -> None:
    text = "word " * 100
    caption = short_caption(text)
    assert caption.startswith("...") and len(caption) <= 223
    assert short_caption("  short   text ") == "short text"
