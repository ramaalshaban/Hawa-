"""Make text safe for the Arabic voice.

It only knows Arabic letters and punctuation. So: units -> Arabic words, numbers -> Arabic words,
then drop any leftover Latin letters.
"""
import re

from num2words import num2words

# Order matters: longer / more specific patterns first.
_UNITS = [
    (re.compile(r"km\s*/\s*h", re.I), " كيلومتر في الساعة "),
    (re.compile(r"°\s*C", re.I), " درجة مئوية "),
    (re.compile(r"°"), " درجة "),
    (re.compile(r"%"), " بالمئة "),
]
_ARABIC_INDIC = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_NUMBER = re.compile(r"(-)?(\d+)(?:[.,](\d+))?")
_DEGREES = re.compile(r"(-)?(?<![\d.,])(\d{1,2})\s*درج(?:ة|ات)(?!\w)")
_LATIN = re.compile(r"[A-Za-z]+")
_SPACES = re.compile(r"\s+")


# درجة is feminine, so its numbers are too (خمس وعشرون درجة). num2words only counts masculine nouns.
_FEM_ONES = ["", "إحدى", "اثنتان", "ثلاث", "أربع", "خمس", "ست", "سبع", "ثماني", "تسع"]
_TENS = ["", "", "عشرون", "ثلاثون", "أربعون", "خمسون", "ستون", "سبعون", "ثمانون", "تسعون"]
_DEGREE_SPECIAL = {
    0: "صفر درجة", 1: "درجة واحدة", 2: "درجتان", 10: "عشر درجات", 11: "إحدى عشرة درجة", 12: "اثنتا عشرة درجة",
}


# The LLM sometimes spells the number out with the masculine form: تسعة درجات -> تسع درجات.
_MASC_TO_FEM = {
    "ثلاثة": "ثلاث", "أربعة": "أربع", "خمسة": "خمس", "ستة": "ست",
    "سبعة": "سبع", "ثمانية": "ثماني", "تسعة": "تسع", "عشرة": "عشر",
}
_SPELLED_DEGREES = re.compile(
    rf"({'|'.join(_MASC_TO_FEM)})(?= درجات(?!\w)| و(?:عشر|ثلاث|أربع|خمس|ست|سبع|ثمان|تسع)(?:ون|ين) درجة(?!\w))"
)


def _degrees_to_words(m: re.Match) -> str:
    n = int(m.group(2))
    tens, ones = divmod(n, 10)
    if n in _DEGREE_SPECIAL:
        words = _DEGREE_SPECIAL[n]
    elif n < 10:
        words = f"{_FEM_ONES[n]} درجات"
    elif n < 20:
        words = f"{_FEM_ONES[ones]} عشرة درجة"
    elif ones == 0:
        words = f"{_TENS[tens]} درجة"
    else:
        words = f"{_FEM_ONES[ones]} و{_TENS[tens]} درجة"
    return f"{'سالب ' if m.group(1) else ''}{words}"


def _number_to_words(m: re.Match) -> str:
    neg, whole, frac = m.group(1), m.group(2), m.group(3)
    words = num2words(int(whole), lang="ar")
    if frac:
        words += " فاصلة " + num2words(int(frac), lang="ar")
    return f" {'سالب ' if neg else ''}{words} "


def normalize_ar(text: str) -> str:
    text = text.translate(_ARABIC_INDIC)
    for pattern, repl in _UNITS:
        text = pattern.sub(repl, text)
    text = _DEGREES.sub(_degrees_to_words, text)
    text = _SPELLED_DEGREES.sub(lambda m: _MASC_TO_FEM[m.group(1)], text)
    text = _NUMBER.sub(_number_to_words, text)
    text = _LATIN.sub(" ", text)
    return _SPACES.sub(" ", text).strip()
