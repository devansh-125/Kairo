"""How Kairo's natural voice says things (D-68): text in, Kokoro's sound symbols out.

Layer 5 (interface), plain functions. Kokoro reads sound symbols ("phonemes"), one character each: `ˈ` before a
stressed vowel, `I` for the "eye" sound, `ʧ` for "ch", `ː` for a long vowel. sherpa-onnx can turn text into them
only for words in Kokoro's word list, and silently skips every other word ("opened", "80", all Hindi). So Kairo
does it itself, word by word:
1. Numbers, units and symbols become words first ("80%" -> "eighty percent", "3.5 GB" -> "three point five gigabytes").
2. English words: Kokoro's word list (178,401 words), also with -s, -ed and -ing added to a word in it.
3. Hindi words written in English letters (Hinglish): a list of common words, then spelling rules.
4. Any other word (a name): espeak-ng, an open source reader, its symbols changed into Kokoro's. Without it: the
   spelling rules, so a word is never skipped.
Tests: NV-01 to NV-10 in TEST_CASES.md.
"""

import ctypes
import re
import threading
from collections.abc import Callable

MAX_PIECE = 400             # Kokoro reads at most 510 symbols at once: a longer sentence is cut at a comma or a space
FIRST_PIECE_LETTERS = 50    # a first sentence longer than this is cut at its first comma: the first sound comes sooner
HINGLISH_SHARE = 6          # an answer is Hinglish when at least 1 word in 6 is clearly Hindi
PUNCTUATION = ",.!?;:—…"
STRESS = "ˈˌ"
VOWEL_SOUNDS = set("AIOQWYaeiouæɑɐɒɔəɚɛɜɪɨʊʌᵊᵻ")

# ---------- English ----------

# Words Kairo says often that the word list lacks or says wrong.
OWN_WORDS = {
    "kairo": "kˈIɹO", "ok": "ˌOkˈA", "whatsapp": "wˈʌtsˌæp", "hinglish": "hˈɪŋɡlɪʃ", "wifi": "wˈIfI",
    "etc": "ɛt sˈɛɾəɹə", "vs": "vˈɜɹsəs",
}
# Capital words said as words, not spelled.
SAID_AS_WORDS = {"ram", "pin", "sim", "rom", "nasa", "wifi", "gif", "jpeg", "ok"}
LETTERS = {
    "a": "ˈA", "b": "bˈi", "c": "sˈi", "d": "dˈi", "e": "ˈi", "f": "ˈɛf", "g": "ʤˈi", "h": "ˈAʧ", "i": "ˈI",
    "j": "ʤˈA", "k": "kˈA", "l": "ˈɛl", "m": "ˈɛm", "n": "ˈɛn", "o": "ˈO", "p": "pˈi", "q": "kjˈu", "r": "ˈɑɹ",
    "s": "ˈɛs", "t": "tˈi", "u": "jˈu", "v": "vˈi", "w": "dˈʌbᵊljˌu", "x": "ˈɛks", "y": "wˈI", "z": "zˈi",
}

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
        "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
SCALES = [(10**12, "trillion"), (10**9, "billion"), (10**6, "million"), (1000, "thousand")]
ORDINALS = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth",
            "twelve": "twelfth"}
UNITS = {"GB": "gigabytes", "MB": "megabytes", "KB": "kilobytes", "TB": "terabytes", "GHz": "gigahertz",
         "MHz": "megahertz", "ms": "milliseconds", "km": "kilometers", "kg": "kilograms", "°C": "degrees"}
MONEY = {"$": "dollars", "₹": "rupees"}
SYMBOLS = {"&": " and ", "+": " plus ", "=": " equals ", "@": " at ", "(": ", ", ")": ", ", " - ": ", ", "–": "—"}

# ---------- Hindi in English letters ----------

# Hindi words whose spelling rules would say them wrong: the word, then how a Hindi speaker says it.
HINDI_SAID = {
    "theek": "ʈʰˈiːk", "thik": "ʈʰˈiːk", "accha": "əʧʧʰˈaː", "acha": "əʧʧʰˈaː", "achha": "əʧʧʰˈaː",
    "haan": "hˈãː", "han": "hˈãː", "yahan": "jəhˈãː", "yahaan": "jəhˈãː", "wahan": "ʋəhˈãː", "wahaan": "ʋəhˈãː",
    "kahan": "kəhˈãː", "kahaan": "kəhˈãː", "jahan": "ʤəhˈãː", "nahin": "nəhˈĩː", "nahi": "nəhˈiː",
    "un": "ʊn", "hum": "hˈəm", "bhai": "bʰˈaːiː", "gana": "ɡˈaːnaː", "gai": "ɡəˈiː",
    "chahiye": "ʧˈaːhɪjeː", "chalu": "ʧˈaːluː", "wala": "ʋˈaːlaː", "wali": "ʋˈaːliː", "wale": "ʋˈaːleː",
    "zyada": "zjˈaːdaː", "jyada": "ʤjˈaːdaː", "awaz": "aːʋˈaːz", "bahar": "bˈaːhəɾ", "main": "mɛ̃ː",
    "mai": "mɛ̃ː", "mein": "mẽː", "me": "meː", "hai": "hɛː", "hain": "hɛ̃ː", "aur": "ɔːɾ", "ya": "jaː",
    "kyunki": "kjˈũːkiː", "dhanyavaad": "dʰənjəʋˈaːd", "shukriya": "ʃʊkɾˈɪjaː", "thoda": "tʰˈoːɽaː",
    "thodi": "tʰˈoːɽiː", "ladka": "lˈəɽkaː", "ladki": "lˈəɽkiː", "padha": "pˈəɽʰaː", "padho": "pˈəɽʰoː",
    "bada": "bˈəɽaː", "badi": "bˈəɽiː", "bade": "bˈəɽeː", "chhota": "ʧʰˈoːʈaː", "chhoti": "ʧʰˈoːʈiː",
}
# Hindi words the spelling rules say well. Together with HINDI_SAID: how Kairo knows an answer is Hinglish.
HINDI_WORDS = {
    "aap", "aapka", "aapki", "aapke", "aapko", "apna", "apni", "apne", "main", "mera", "meri", "mere", "mujhe",
    "maine", "hum", "hamara", "tum", "tumhe", "tumhara", "tera", "teri", "tujhe", "yeh", "ye", "woh", "wo", "is",
    "us", "in", "isko", "usko", "unko", "inko", "isme", "usme", "inme", "unme", "iska", "uska", "unka", "inka",
    "kya", "kyun", "kyon", "kaise", "kaisa", "kaisi", "kab", "kaun", "kaunsa", "konsa", "kitna", "kitni", "kitne",
    "kuch", "kuchh", "sab", "sabhi", "koi", "hai", "hain", "tha", "thi", "ho", "hoon", "hun", "hoga", "hogi",
    "honge", "hua", "hui", "hue", "raha", "rahi", "rahe", "rahega", "chuka", "chuki", "gaya", "gayi", "gaye",
    "diya", "diye", "di", "dia", "liya", "liye", "li", "lia", "kiya", "kiye", "kia", "kar", "karo", "karna",
    "karke", "karta", "karti", "karte", "karun", "karenge", "kardo", "do", "de", "dena", "dijiye", "kijiye",
    "lijiye", "le", "lo", "lena", "ja", "jao", "jana", "jaye", "aa", "aao", "aaye", "aaya", "aayi", "chal",
    "chalo", "chala", "chali", "chalao", "chalaa", "chaliye", "khol", "kholo", "kholna", "khul", "khula", "khuli",
    "band", "dekh", "dekho", "dekhna", "dekhiye", "bata", "batao", "bataiye", "bol", "bolo", "boliye", "sun",
    "suno", "suniye", "rakh", "rakho", "bhej", "bhejo", "bheja", "bheji", "likh", "likho", "padh", "samajh",
    "samjha", "pata", "sakta", "sakti", "sakte", "mil", "mila", "mili", "mile", "milega", "chahte", "chahta",
    "chahti", "lag", "laga", "lagi", "lage", "lagao", "ruk", "ruko", "mat", "na", "nahi", "nahin", "haan", "han",
    "ji", "toh", "to", "bhi", "se", "ka", "ki", "ke", "ko", "ne", "par", "pe", "me", "mein", "aur", "ya",
    "lekin", "magar", "agar", "jab", "ab", "abhi", "phir", "fir", "dobara", "jaldi", "baad", "pehle",
    "upar", "neeche", "niche", "andar", "bahar", "saath", "sirf", "bas", "bilkul", "zaroor", "shuru", "khatam",
    "theek", "thik", "accha", "acha", "achha", "yaar", "bhai", "dost", "naam", "kaam", "gaana", "gaane", "gana",
    "awaaz", "awaz", "tez", "dheere", "dheema", "kam", "zyada", "jyada", "paani", "din", "raat", "kal", "aaj",
    "subah", "shaam", "baje", "ghanta", "minat", "yahan", "yahaan", "wahan", "wahaan", "kahan", "kahaan", "jahan",
    "yahi", "wahi", "aise", "waise", "jaise", "jaisa", "kyunki", "matlab", "shukriya", "dhanyavaad", "chahiye",
    "chalu", "wala", "wali", "wale", "thoda", "thodi", "naya", "nayi", "naye", "purana", "purani", "sabse",
    "pura", "puri", "poora", "khud", "humesha", "kabhi", "zara", "bada", "badi", "bade", "chhota", "chhoti",
    "ladka", "ladki", "ghar", "kamra", "kitab", "padha", "padho", "ek", "sa", "si",
}
# Not here on purpose: "tab" and "hi" (in Kairo's answers they are a browser tab and a greeting), and "the".
# Small Hindi words said without stress.
HINDI_LIGHT = {"hai", "hain", "ka", "ki", "ke", "ko", "se", "ne", "me", "mein", "to", "toh", "bhi", "hi", "ho", "na",
               "ya", "aur", "par", "pe", "main", "mai"}
HINDI_SOUNDS = [  # longest spelling first
    ("cchh", "ʧʧʰ"), ("cch", "ʧʧʰ"), ("chh", "ʧʰ"), ("ch", "ʧ"), ("kh", "kʰ"), ("gh", "ɡʰ"), ("jh", "ʤʰ"),
    ("th", "tʰ"), ("dh", "dʰ"), ("ph", "pʰ"), ("bh", "bʰ"), ("sh", "ʃ"),
    ("aa", "aː"), ("ai", "ɛː"), ("au", "ɔː"), ("ee", "iː"), ("ii", "iː"), ("ei", "eː"), ("oo", "uː"), ("uu", "uː"),
    ("ou", "oː"), ("a", "ə"), ("e", "eː"), ("i", "ɪ"), ("o", "oː"), ("u", "ʊ"),
    ("b", "b"), ("c", "k"), ("d", "d"), ("f", "f"), ("g", "ɡ"), ("h", "h"), ("j", "ʤ"), ("k", "k"), ("l", "l"),
    ("m", "m"), ("n", "n"), ("p", "p"), ("q", "k"), ("r", "ɾ"), ("s", "s"), ("t", "t"), ("v", "ʋ"), ("w", "ʋ"),
    ("x", "ks"), ("y", "j"), ("z", "z"),
]
NASAL_ENDINGS = [("aon", "aːõː"), ("ain", "ɛ̃ː"), ("ein", "ẽː"), ("oon", "ũː"), ("on", "õː"), ("un", "ũː")]
DEVANAGARI = re.compile(r"[\u0900-\u097f]")
# Kokoro writes a nasal vowel as the vowel plus a separate mark (U+0303). "ũ" as ONE character is not a Kokoro
# symbol and would be dropped, so every nasal vowel is split in two before it leaves this module.
SPLIT_TILDES = str.maketrans({"\u00e3": "a\u0303", "\u1ebd": "e\u0303", "\u0129": "i\u0303", "\u00f5": "o\u0303",
                              "\u0169": "u\u0303"})
HINDI_VOWELS = set("əaɪiʊueoɛɔ")

# ---------- espeak-ng's sounds into Kokoro's (misaki's own table, American English) ----------

TIE = "\u0361"  # espeak joins two-letter sounds with this: a͡ɪ
ESPEAK_TO_KOKORO = [
    ("ʔˌn\u0329", "tᵊn"), ("ʔn\u0329", "tᵊn"), ("ʔn", "tᵊn"), ("ʔ", "t"),
    (f"a{TIE}ɪ", "I"), (f"a{TIE}ʊ", "W"), (f"e{TIE}ɪ", "A"), (f"o{TIE}ʊ", "O"), (f"ɔ{TIE}ɪ", "Y"),
    (f"d{TIE}ʒ", "ʤ"), (f"t{TIE}ʃ", "ʧ"), (f"ə{TIE}l", "ᵊl"),
    ("ɜːɹ", "ɜɹ"), ("ɜː", "ɜɹ"), ("ɚ", "əɹ"), ("ɐ", "ə"), ("e", "A"), ("r", "ɹ"), ("x", "k"), ("ç", "k"), ("ɬ", "l"),
    ("ɪə", "iə"), ("ː", ""), ("ʲ", ""), (TIE, ""),
]
# espeak's Hindi voice (for a word written in Devanagari): Kokoro has no ɦ, and no mark for a dental t.
ESPEAK_HINDI_TO_KOKORO = [("ɦ", "h"), ("\u032a", ""), (TIE, ""), ("ɐ", "ə")]


# ---------- Text to words ----------


def number_words(number: int) -> str:
    """12 -> "twelve", 1234 -> "one thousand two hundred thirty four". Very long numbers are said digit by digit."""
    if number < 0:
        return f"minus {number_words(-number)}"
    if number >= 10**15:
        return " ".join(ONES[int(digit)] for digit in str(number))
    if number < 20:
        return ONES[number]
    if number < 100:
        return TENS[number // 10] + (f" {ONES[number % 10]}" if number % 10 else "")
    if number < 1000:
        return f"{ONES[number // 100]} hundred" + (f" {number_words(number % 100)}" if number % 100 else "")
    for size, name in SCALES:
        if number >= size:
            rest = number % size
            return f"{number_words(number // size)} {name}" + (f" {number_words(rest)}" if rest else "")
    return ""


def ordinal_words(number: int) -> str:
    """2 -> "second", 21 -> "twenty first", 40 -> "fortieth"."""
    *start, last = number_words(number).split()
    if last in ORDINALS:
        last = ORDINALS[last]
    elif last.endswith("y"):
        last = last[:-1] + "ieth"
    else:
        last += "th"
    return " ".join([*start, last])


def _decimal(match: re.Match[str]) -> str:
    whole, part = match.group(1), match.group(2)
    return f"{number_words(int(whole))} point {' '.join(ONES[int(digit)] for digit in part)}"


def _time(match: re.Match[str]) -> str:
    hours, minutes = int(match.group(1)), int(match.group(2))
    if minutes == 0:
        return f"{number_words(hours)} o'clock"
    return f"{number_words(hours)} {'oh ' if minutes < 10 else ''}{number_words(minutes)}"


def _unit(match: re.Match[str]) -> str:
    amount, unit = match.group(1), UNITS[match.group(2)]
    return f"{amount} {unit[:-1] if amount == '1' else unit}"


def normalize(text: str) -> str:
    """Say numbers, units and symbols as words: "80%" -> "eighty percent", "report.pdf" -> "report dot pdf"."""
    text = text.replace("’", "'").replace("‘", "'").replace("“", "").replace("”", "").replace('"', "")
    text = re.sub(r"\be\.g\.", " for example ", text, flags=re.IGNORECASE)
    text = re.sub(r"\bi\.e\.", " that is ", text, flags=re.IGNORECASE)
    text = re.sub(r"([$₹])\s?(\d[\d,]*(?:\.\d+)?)", lambda match: f"{match.group(2)} {MONEY[match.group(1)]}", text)
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s?%", r"\1 percent", text)
    units = "|".join(re.escape(unit) for unit in UNITS)
    text = re.sub(rf"(\d+(?:\.\d+)?)\s?({units})(?![A-Za-z])", _unit, text)
    text = re.sub(r"\b(\d+)(st|nd|rd|th)\b", lambda match: ordinal_words(int(match.group(1))), text)
    text = re.sub(r"\b(\d{1,2}):(\d{2})\b", _time, text)
    text = re.sub(r"(\d+)\.(\d+)", _decimal, text)
    text = re.sub(r"(^|\s)-(\d)", r"\1minus \2", text)
    text = re.sub(r"\d+", lambda match: f" {number_words(int(match.group()))} ", text)
    text = re.sub(r"(?<=[A-Za-z])\.(?=[A-Za-z])", " dot ", text)
    for symbol, words in SYMBOLS.items():
        text = text.replace(symbol, words)
    text = re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z])", " ", text).replace("।", ".").replace("॥", ".")
    text = re.sub(r"[^\w\s'\u0900-\u097f" + re.escape(PUNCTUATION) + "]", " ", text).replace("_", " ")
    marks = re.escape(PUNCTUATION)
    text = re.sub(rf"\s+([{marks}])", r"\1", text)
    text = re.sub(r"[,;:—]+(?=[.!?…])", "", text)          # "(12 GB)." -> "12 GB." not "12 GB,."
    text = re.sub(rf"([{marks}])[{marks}]+", r"\1", text)    # one mark where several met
    return " ".join(text.split()).lstrip(PUNCTUATION + " ")


def sentences(text: str) -> list[str]:
    """Cut text into sentences, each ending in a mark. A long first sentence is cut at its first comma, so Kairo's
    first sound comes sooner."""
    parts = [part.strip() for part in re.split(r"(?<=[.!?…])\s+|\n+", text) if part.strip()]
    if parts and len(parts[0]) > FIRST_PIECE_LETTERS and "," in parts[0]:
        head, tail = parts[0].split(",", 1)
        if len(head.split()) >= 2 and tail.strip():
            parts[0:1] = [f"{head},", tail.strip()]
    return [part if part[-1] in PUNCTUATION else f"{part}." for part in parts]


def words_of(sentence: str) -> list[str]:
    """Words and marks of a sentence: "Done, it's open." -> ["Done", ",", "it's", "open", "."]."""
    # Devanagari first: its vowel signs (ी, ो) are not "letters" to Python, so "ठीक" would fall apart
    return re.findall(r"[\u0900-\u0963\u0966-\u097f]+|[^\W\d_]+(?:'[^\W\d_]+)*|[" + re.escape(PUNCTUATION) + "]",
                      sentence)


# ---------- Hindi ----------


def hindi(word: str) -> str:
    """A Hindi word written in English letters, said the Hindi way: "kholo" -> "kʰˈoːloː"."""
    word = word.lower()
    if word in HINDI_SAID:
        return HINDI_SAID[word].translate(SPLIT_TILDES)
    sounds, ending = _hindi_sounds(word)
    return sounds + ending if word in HINDI_LIGHT else _hindi_stress(sounds + ending)


def _hindi_sounds(word: str) -> tuple[str, str]:
    """The sounds of a Hindi word by its spelling, and a nasal ending ("hoon" -> "h", "ũː")."""
    ending = ""
    for spelling, sound in NASAL_ENDINGS:
        before = word[-len(spelling) - 1:-len(spelling)]
        if word.endswith(spelling) and before and not (spelling in ("on", "un") and before in "aeiou"):
            word, ending = word[:-len(spelling)], sound  # "hoon", "kyun", "logon"; not "kaun"
            break
    if len(word) > 2 and word[-1] == "h" and word[-2] in "aeiou":  # "yeh", "woh", "toh": the h is silent
        word = word[:-1]
    sounds: list[str] = []
    position = 0
    while position < len(word):
        spelling, sound = next(((spelling, sound) for spelling, sound in HINDI_SOUNDS
                                if word.startswith(spelling, position)), (word[position], ""))
        position += len(spelling)
        at_end = position == len(word) and not ending
        if spelling == "a" and (at_end or (position < len(word) and word[position] in "eiou")):
            sound = "aː"  # "kya", "raha"; "batao", "jao"
        elif spelling in ("i", "u") and at_end:
            sound = {"ɪ": "iː", "ʊ": "uː"}[sound]  # "abhi", "chalu"
        elif spelling == "e" and position < len(word) and word[position] == "h":
            sound = "eː"  # "pehle": the h only makes the e long
            position += 1
        sounds.append(sound)
    return "".join(sounds), ending.translate(SPLIT_TILDES)


def _hindi_stress(sounds: str) -> str:
    """Stress the first heavy syllable, else the first vowel: "kʰoːloː" -> "kʰˈoːloː", "kəɾtaː" -> "kˈəɾtaː".
    Heavy = a long vowel, or a short one closed by a consonant (two before the next vowel, or one at the end)."""
    vowels = [index for index, sound in enumerate(sounds) if sound in HINDI_VOWELS]
    if not vowels:
        return sounds
    heavy = [index for index, following in zip(vowels, [*vowels[1:], len(sounds)], strict=True)
             if _is_heavy(sounds[index + 1:following], at_end=following == len(sounds))]
    place = (heavy or vowels)[0]
    return sounds[:place] + "ˈ" + sounds[place:]


def _is_heavy(after: str, at_end: bool) -> bool:
    """`after` = what comes between this vowel and the next one."""
    if after.replace("\u0303", "").startswith("ː"):
        return True
    consonants = len(after.replace("ʰ", ""))
    return consonants >= 2 or (at_end and consonants == 1)


# ---------- espeak-ng ----------


class Espeak:
    """espeak-ng (open source, GPL-3.0), through the espeakng-loader package: the sounds of an English word that
    is not in Kokoro's word list (a name), or of a word in Devanagari ("hi"). Loaded on first use; it answers None
    when it is not installed."""

    def __init__(self) -> None:
        self._library: ctypes.CDLL | None = None
        self._tried = False
        self._language = ""
        self._lock = threading.Lock()  # espeak is not safe for two threads at once

    def __call__(self, word: str, language: str = "en-us") -> str | None:
        with self._lock:
            library = self._load()
            if library is None:
                return None
            if language != self._language:
                library.espeak_SetVoiceByName(language.encode())
                self._language = language
            text = ctypes.c_char_p(word.encode("utf-8"))
            pointer = ctypes.pointer(text)
            mode = 0x02 | 0x80 | (ord(TIE) << 8)  # IPA symbols, joined with the tie
            parts = []
            while text.value:
                part = library.espeak_TextToPhonemes(pointer, 1, mode)  # 1 = the text is UTF-8
                if not part:
                    break
                parts.append(part.decode("utf-8"))
        return from_espeak(" ".join(parts), language)

    def _load(self) -> ctypes.CDLL | None:
        if not self._tried:
            self._tried = True
            try:
                import espeakng_loader

                library = ctypes.cdll.LoadLibrary(espeakng_loader.get_library_path())
                if library.espeak_Initialize(0x02, 0, espeakng_loader.get_data_path().encode(), 0) <= 0:
                    return None  # 0x02 = make no sound, only read
                library.espeak_TextToPhonemes.restype = ctypes.c_char_p
                library.espeak_TextToPhonemes.argtypes = [ctypes.POINTER(ctypes.c_char_p), ctypes.c_int, ctypes.c_int]
                self._library = library
            except (ImportError, OSError, AttributeError):
                self._library = None
        return self._library


def from_espeak(sounds: str, language: str = "en-us") -> str:
    """espeak's symbols into Kokoro's: "kˈa͡ɪɹo͡ʊ" -> "kˈIɹO"."""
    for old, new in ESPEAK_TO_KOKORO if language.startswith("en") else ESPEAK_HINDI_TO_KOKORO:
        sounds = sounds.replace(old, new)
    return re.sub(r"(\S)\u0329", r"ᵊ\1", sounds).replace("\u0329", "").translate(SPLIT_TILDES)


# ---------- The pronouncer ----------


class Pronouncer:
    """Turns an answer into pieces of Kokoro's sound symbols, one per sentence.

    `words` is Kokoro's word list (word -> sounds). `espeak(word, language)` says unknown words (None: the spelling
    rules).
    """

    def __init__(self, words: dict[str, str], espeak: Callable[[str, str], str | None] | None = None) -> None:
        self.words = words
        self.espeak = espeak

    def pieces(self, text: str) -> list[str]:
        """The text as pieces of sounds, one per sentence, each short enough for Kokoro."""
        said = sentences(normalize(text))
        hinglish = self.is_hinglish(" ".join(said))
        pieces = [part for sentence in said for part in _fit(self.sentence(sentence, hinglish))]
        return [piece for piece in pieces if piece.strip(" " + PUNCTUATION)]

    def is_hinglish(self, text: str) -> bool:
        """True when the answer is Hinglish: at least 1 word in HINGLISH_SHARE is Hindi and not English."""
        words = [word.lower() for word in words_of(text) if word not in PUNCTUATION]
        hindi_only = sum(1 for word in words
                         if (word in HINDI_WORDS or word in HINDI_SAID) and word not in self.words)
        return hindi_only > 0 and hindi_only * HINGLISH_SHARE >= len(words)

    def sentence(self, sentence: str, hinglish: bool = False) -> str:
        """One sentence's sounds: words with a space between them, marks right after the word."""
        said: list[str] = []
        items = words_of(sentence)
        for index, item in enumerate(items):
            if item in PUNCTUATION:
                if said:
                    said[-1] += item
                continue
            sound = self.word(item, hinglish)
            if item.lower() == "the":
                following = next((self.word(other, hinglish) for other in items[index + 1:]
                                  if other not in PUNCTUATION), "")
                sound = "ði" if following.lstrip(STRESS)[:1] in VOWEL_SOUNDS else "ðə"
            if sound:
                said.append(sound)
        return " ".join(said).translate(SPLIT_TILDES)

    def word(self, word: str, hinglish: bool = False) -> str:
        """One word's sounds. Never "": a word Kairo cannot find is said by espeak or the spelling rules."""
        lower = word.lower()
        if DEVANAGARI.search(word):
            return (self.espeak(word, "hi") if self.espeak else None) or ""
        if hinglish and (lower in HINDI_SAID or lower in HINDI_WORDS):
            return hindi(lower)
        if lower in OWN_WORDS:
            return OWN_WORDS[lower]
        if lower == "a":
            return "ə"
        if word.isupper() and 2 <= len(word) <= 5 and lower not in SAID_AS_WORDS:
            return spell(word)  # "PDF" -> P D F
        if re.fullmatch(r"[A-Z]{2,5}s", word):
            return spell(word[:-1]) + "z"  # "PDFs"
        found = self.english(lower)
        if found:
            return found
        if lower.endswith("'s") and len(lower) > 2:
            return _plural(self.word(word[:-2], hinglish))
        if lower.isascii() and not re.search(r"[aeiouy]", lower):
            return spell(lower)  # "pdf", "txt": no vowel, so letters
        parts = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", word)
        if len(parts) > 1:  # "OneDrive" -> One Drive
            return " ".join(self.word(part, hinglish) for part in parts)
        if hinglish or lower in HINDI_WORDS or lower in HINDI_SAID:
            return hindi(lower)
        return (self.espeak(lower, "en-us") if self.espeak else None) or hindi(lower)

    def english(self, word: str) -> str | None:
        """An English word from Kokoro's word list, also with -s, -ed or -ing added to a word in it."""
        if word in self.words:
            return self.words[word]
        for ending, stems, add in ENDINGS:
            if word.endswith(ending) and len(word) > len(ending) + 1:
                for stem in stems(word):
                    if stem in self.words:
                        return add(self.words[stem])
        return None


def spell(word: str) -> str:
    """Say a word letter by letter: "PDF" -> "pˈi dˈi ˈɛf"."""
    return " ".join(LETTERS[letter] for letter in word.lower() if letter in LETTERS)


def _last_sound(sounds: str) -> str:
    return sounds.rstrip(STRESS + "ː")[-1:]


def _plural(sounds: str) -> str:
    """Add the -s sound: "box" + ᵻz, "file" + z, "stop" + s."""
    last = _last_sound(sounds)
    return sounds + ("ᵻz" if last in "szʃʒʧʤ" else "s" if last in "ptkfθ" else "z")


def _past(sounds: str) -> str:
    """Add the -ed sound: "open" + d, "stop" + t, "start" + ᵻd."""
    last = _last_sound(sounds)
    return sounds + ("ᵻd" if last in "td" else "t" if last in "pkfθʃsʧ" else "d")


def _doubled(word: str, cut: int) -> list[str]:
    """ "stopped" -> ["stop"]: the stem when its last letter was doubled before the ending."""
    stem = word[:-cut]
    return [stem[:-1]] if len(stem) > 2 and stem[-1] == stem[-2] else []


ENDINGS: list[tuple[str, Callable[[str], list[str]], Callable[[str], str]]] = [
    ("ies", lambda word: [word[:-3] + "y"], _plural),
    ("es", lambda word: [word[:-2], word[:-1]], _plural),
    ("s", lambda word: [word[:-1]], _plural),
    ("ied", lambda word: [word[:-3] + "y"], _past),
    ("ed", lambda word: [word[:-2], word[:-1], *_doubled(word, 2)], _past),
    ("ing", lambda word: [word[:-3], word[:-3] + "e", *_doubled(word, 3)], lambda sounds: sounds + "ɪŋ"),
]


def _fit(sounds: str) -> list[str]:
    """Cut a too-long piece at commas, then at spaces, so each part fits Kokoro's limit."""
    if len(sounds) <= MAX_PIECE:
        return [sounds]
    cut = sounds.rfind(", ", 0, MAX_PIECE)
    if cut <= 0:
        cut = sounds.rfind(" ", 0, MAX_PIECE)
    if cut <= 0:
        cut = MAX_PIECE
    return [sounds[:cut + 1].strip(), *_fit(sounds[cut + 1:].strip())]
