"""Tests for how Kairo's natural voice says things (D-68): NV-01 to NV-10 in TEST_CASES.md.

A small word list stands in for Kokoro's 178,401 words (the lines are copied from it), and a fake espeak for the
real one, so the tests need no download.
"""

import importlib.util
from pathlib import Path

import pytest

from interfaces import pronounce
from interfaces.pronounce import (
    MAX_PIECE,
    Espeak,
    Pronouncer,
    from_espeak,
    hindi,
    normalize,
    number_words,
    ordinal_words,
    sentences,
    spell,
)

# Lines of Kokoro's own word list (lexicon-us-en.txt), spaces removed.
WORDS = {
    "your": "jʊɹ", "battery": "bˈæɾəɹi", "is": "ɪz", "full": "fˈʊl", "open": "ˈOpᵊn", "download": "dˈWnlˌOd",
    "close": "klˈOs", "stop": "stˈɑp", "copy": "kˈɑpi", "box": "bˈɑks", "start": "stˈɑɹt", "file": "fˈIl",
    "app": "ˈæp", "the": "ði", "a": "A", "eighty": "ˈAɾi", "percent": "pəɹsˈɛnt", "one": "wˈʌn", "drive": "dɹˈIv",
    "report": "ɹəpˈɔɹt", "dot": "dˈɑt", "youtube": "jˈutˌub", "done": "dˈʌn", "main": "mˈAn", "me": "mi",
    "to": "tu", "do": "du", "check": "ʧˈɛk", "what": "wˈʌt", "you": "ju", "want": "wˈɑnt", "it's": "ɪts",
    "charging": "ʧˈɑɹʤɪŋ", "and": "ænd", "music": "mjˈuzɪk", "song": "sˈɔŋ", "playing": "plˈAɪŋ",
    "now": "nˈW", "minute": "mˈɪnət", "okay": "ˌOkˈA", "hour": "ˈWəɹ", "in": "ɪn",
}
# Every symbol Kokoro knows (its tokens.txt), the space included.
KOKORO_SYMBOLS = set(";:,.!?—…\"()“” \u0303ʣʥʦʨᵝꭧAIOQSTWYᵊabcdefhijklmnopqrstuvwxyzɑɐɒæβɔɕçɖðʤəɚɛɜɟɡɥɨɪʝɯɰŋɳɲɴøɸθœɹɾɻʁɽ"
                     "ʂʃʈʧʊʋʌɣɤχʎʒʔˈˌːʰʲ↓→↗↘ᵻ")


def fake_espeak(word: str, language: str) -> str | None:
    """What the real espeak says, already in Kokoro's symbols, for the few words these tests use."""
    return {"zorblat": "zˈɔɹblæt", "arijit": "ˈæɹɪʤˌɪt"}.get(word)


@pytest.fixture
def kairo() -> Pronouncer:
    return Pronouncer(WORDS, fake_espeak)


# ---------- NV-01 English from the word list ----------


def test_english_from_the_word_list(kairo: Pronouncer) -> None:
    """NV-01: the word list's sounds, one space between words, the full stop kept."""
    assert kairo.pieces("Your battery is full.") == ["jʊɹ bˈæɾəɹi ɪz fˈʊl."]


# ---------- NV-02 word endings ----------


@pytest.mark.parametrize(("word", "said"), [
    ("opened", "ˈOpᵊnd"), ("downloads", "dˈWnlˌOdz"), ("closing", "klˈOsɪŋ"), ("stopped", "stˈɑpt"),
    ("copies", "kˈɑpiz"), ("boxes", "bˈɑksᵻz"), ("started", "stˈɑɹtᵻd"), ("files", "fˈIlz"), ("stops", "stˈɑps"),
    ("Kairo's", "kˈIɹOz"), ("copied", "kˈɑpid"), ("stopping", "stˈɑpɪŋ"),
])
def test_word_endings_are_added_to_known_words(kairo: Pronouncer, word: str, said: str) -> None:
    """NV-02: a word not in the list, but its stem is: never skipped (sherpa-onnx skipped "opened")."""
    assert kairo.word(word) == said


# ---------- NV-03 "a" and "the" ----------


def test_a_and_the(kairo: Pronouncer) -> None:
    """NV-03: "a" is ə (the list has the letter's name); "the" is ði before a vowel sound, ðə before a consonant."""
    assert kairo.sentence("A file.") == "ə fˈIl."
    assert kairo.sentence("Open the app.") == "ˈOpᵊn ði ˈæp."
    assert kairo.sentence("Open the file.") == "ˈOpᵊn ðə fˈIl."
    assert kairo.sentence("In the hour.").startswith("ɪn ði")


# ---------- NV-04 numbers and units ----------


@pytest.mark.parametrize(("text", "said"), [
    ("80%", "eighty percent"),
    ("3.5 GB", "three point five gigabytes"),
    ("1 GB", "one gigabyte"),
    ("1,234", "one thousand two hundred thirty four"),
    ("the 2nd", "the second"),
    ("the 21st and 40th", "the twenty first and fortieth"),
    ("at 10:30", "at ten thirty"),
    ("at 10:05", "at ten oh five"),
    ("at 9:00", "at nine o'clock"),
    ("-5 degrees", "minus five degrees"),
    ("$5", "five dollars"),
    ("₹500", "five hundred rupees"),
    ("Profile13", "Profile thirteen"),
    ("2,500,000", "two million five hundred thousand"),
])
def test_numbers_and_units_become_words(text: str, said: str) -> None:
    """NV-04: sherpa-onnx skipped "80" entirely; Kairo says every number."""
    assert normalize(text) == said


def test_number_words() -> None:
    assert number_words(0) == "zero"
    assert number_words(105) == "one hundred five"
    assert number_words(2026) == "two thousand twenty six"
    assert number_words(-3) == "minus three"
    assert number_words(10**16) == "one " + "zero " * 15 + "zero"  # too long: digit by digit
    assert ordinal_words(12) == "twelfth"
    assert ordinal_words(3) == "third"


# ---------- NV-05 capitals, joined words, files ----------


def test_capitals_joined_words_and_files(kairo: Pronouncer) -> None:
    """NV-05: short capital words are spelled, joined words are split, file names and sites are read out."""
    assert kairo.word("PDF") == spell("PDF") == "pˈi dˈi ˈɛf"
    assert kairo.word("PDFs") == "pˈi dˈi ˈɛfz"
    assert kairo.word("OK") == "ˌOkˈA"
    assert kairo.word("RAM") != spell("RAM")  # said as a word
    assert kairo.word("OneDrive") == "wˈʌn dɹˈIv"
    assert normalize("report.pdf") == "report dot pdf"
    assert normalize("youtube.com") == "youtube dot com"
    assert kairo.sentence(normalize("report.pdf")) == "ɹəpˈɔɹt dˈɑt pˈi dˈi ˈɛf"  # no vowel: spelled


def test_symbols_and_marks(kairo: Pronouncer) -> None:
    """Symbols become words or pauses; one mark where several met; no mark at the start."""
    assert normalize("Music & video") == "Music and video"
    assert normalize("3 files (12 GB).") == "three files, twelve gigabytes."
    assert normalize("Wi-Fi is on") == "Wi Fi is on"
    assert normalize(", hello") == "hello"
    assert normalize("“Done!”") == "Done!"
    assert normalize("e.g. this") == "for example this"


# ---------- NV-06 unknown English words ----------


def test_unknown_words_go_to_espeak(kairo: Pronouncer) -> None:
    """NV-06: a name not in the list is read by espeak (here a fake)."""
    assert kairo.word("Zorblat") == "zˈɔɹblæt"


def test_without_espeak_a_word_is_still_said() -> None:
    """NV-06: espeak missing: the spelling rules say it, never "" (sherpa-onnx skipped such words)."""
    assert Pronouncer(WORDS).word("zorblat") != ""


@pytest.mark.parametrize(("espeak", "kokoro"), [
    ("kˈa͡ɪɹo͡ʊ", "kˈIɹO"),              # Kairo: a͡ɪ -> I, r -> ɹ, o͡ʊ -> O
    ("wˈɜːld", "wˈɜɹld"),                 # world: ː dropped, ɜ gets its ɹ
    ("spˈɑːɾᵻfˌa͡ɪ", "spˈɑɾᵻfˌI"),          # Spotify
    ("d͡ʒˈɑːb", "ʤˈɑb"),                   # job: the joined two letters become one symbol
])
def test_espeak_symbols_become_kokoros(espeak: str, kokoro: str) -> None:
    """NV-06: espeak's symbols changed into Kokoro's (misaki's own table)."""
    assert from_espeak(espeak) == kokoro


def test_espeak_hindi_symbols_become_kokoros() -> None:
    """A Devanagari word goes to espeak's Hindi voice: ɦ becomes h (Kokoro has no ɦ), the dental mark goes."""
    assert from_espeak("ɦˈɛː t̪ˈaː", "hi") == "hˈɛː tˈaː"


@pytest.mark.skipif(importlib.util.find_spec("espeakng_loader") is None, reason="espeakng-loader is not installed")
def test_the_real_espeak_reads_a_name() -> None:
    """NV-06 with the real espeak-ng (it only reads; it never makes a sound)."""
    assert Espeak()("kairo") == "kˈIɹO"


# ---------- NV-07, NV-08 Hinglish ----------


def test_a_hinglish_answer_gets_hindi_sounds(kairo: Pronouncer) -> None:
    """NV-07: Hindi sounds for the Hindi words, the word list's sounds for YouTube."""
    assert kairo.pieces("Theek hai, maine YouTube khol diya hai.") == [
        "ʈʰˈiːk hɛː, mˈɛːneː jˈutˌub kʰˈoːl dɪjˈaː hɛː."]


def test_hinglish_is_found_by_its_hindi_words(kairo: Pronouncer) -> None:
    assert kairo.is_hinglish("Battery 80 percent hai.")
    assert kairo.is_hinglish("Main abhi check karta hoon.")
    assert not kairo.is_hinglish("Your battery is full.")
    assert not kairo.is_hinglish("Open the main file and do it now, then check your music and the song.")


def test_words_in_both_languages_follow_the_answer(kairo: Pronouncer) -> None:
    """NV-08: "main", "me", "to", "do" are Hindi in a Hinglish answer and English in an English one."""
    hinglish = kairo.pieces("Main abhi check karta hoon, file mujhe do.")[0]
    english = kairo.pieces("Do you want me to check the main file?")[0]
    assert hinglish.startswith("m\u025b\u0303\u02d0 ") and "dˈoː" in hinglish
    assert english.startswith("du ju wˈɑnt mi tu ʧˈɛk ðə mˈAn")


# ---------- NV-09 Hindi spelling rules ----------


@pytest.mark.parametrize(("word", "said"), [
    ("chalao", "ʧəlˈaːoː"), ("batao", "bətˈaːoː"), ("abhi", "əbʰˈiː"), ("gaana", "ɡˈaːnaː"),
    ("dekho", "dˈeːkʰoː"), ("kholna", "kʰˈoːlnaː"), ("kaun", "kˈɔːn"), ("karta", "kˈəɾtaː"),
    ("pehle", "pˈeːleː"), ("yeh", "jˈeː"), ("mujhe", "mʊʤʰˈeː"), ("samajh", "səmˈəʤʰ"),
    ("hoon", "hˈu\u0303ː"), ("kyun", "kjˈu\u0303ː"), ("logon", "lˈoːɡo\u0303ː"),
    ("yahan", "jəhˈa\u0303ː"), ("hai", "hɛː"), ("ka", "kaː"),
])
def test_hindi_spelling_rules(word: str, said: str) -> None:
    """NV-09: long vowels, aspirated consonants, the nasal endings, stress on the first heavy syllable."""
    assert hindi(word) == said


def test_nasal_vowels_are_kokoro_symbols() -> None:
    """A nasal vowel is the vowel plus a separate mark: "ũ" as one character is not a Kokoro symbol."""
    for word in ("hoon", "haan", "nahin", "mein", "logon", "main", "hain"):
        assert set(hindi(word)) <= KOKORO_SYMBOLS, word


# ---------- NV-10 pieces ----------


def test_one_piece_per_sentence(kairo: Pronouncer) -> None:
    """NV-10: each sentence is its own piece, so Kairo can start saying the first while the next is made."""
    assert kairo.pieces("Done. It's charging! Okay?") == ["dˈʌn.", "ɪts ʧˈɑɹʤɪŋ!", "ˌOkˈA?"]
    assert kairo.pieces("Done") == ["dˈʌn."]  # a full stop is added, so the voice ends like a sentence
    assert kairo.pieces("  ...  ") == []


def test_a_long_first_sentence_is_cut_at_its_first_comma() -> None:
    """NV-10: the first sound comes sooner."""
    first = "Your battery is full now, and it's charging, and the music is playing on YouTube for you."
    assert sentences(first)[:1] == ["Your battery is full now,"]
    assert sentences("Done, it's charging.") == ["Done, it's charging."]  # short: kept whole


def test_no_piece_is_too_long_for_kokoro(kairo: Pronouncer) -> None:
    """NV-10: a 900-letter sentence is cut at commas, then spaces."""
    pieces = kairo.pieces(" ".join(["your battery is full,"] * 40) + ".")
    assert len(pieces) > 1 and all(len(piece) <= MAX_PIECE for piece in pieces)
    pieces = kairo.pieces(" ".join(["your battery is full"] * 40) + ".")
    assert len(pieces) > 1 and all(len(piece) <= MAX_PIECE for piece in pieces)


def test_only_kokoro_symbols_come_out(kairo: Pronouncer) -> None:
    """NV-10: whatever the answer holds, every symbol is one Kokoro knows."""
    answer = ("Theek hai! Maine 3 PDFs khol di, aur gaana yahan chal raha hai. Arijit's song: 12.5 GB (80%) "
              "at 10:30 — okay? Haan, nahin, hoon, mein... ₹500 & $5; zorblat.")
    for piece in kairo.pieces(answer):
        assert set(piece) <= KOKORO_SYMBOLS, piece


def test_devanagari_goes_to_espeaks_hindi_voice() -> None:
    """A word in Devanagari is not dropped: espeak's Hindi voice reads it (here a fake)."""
    asked: list[tuple[str, str]] = []

    def espeak(word: str, language: str) -> str:
        asked.append((word, language))
        return "ʈʰˈiːk"

    assert Pronouncer(WORDS, espeak).pieces("ठीक।") == ["ʈʰˈiːk."]
    assert asked == [("ठीक", "hi")]  # the whole word, its vowel sign included


def test_the_module_never_uses_the_network() -> None:
    """The pronouncer is plain Python: no downloads, no sockets."""
    source = Path(pronounce.__file__).read_text(encoding="utf-8")
    assert "socket" not in source and "http" not in source and "requests" not in source
