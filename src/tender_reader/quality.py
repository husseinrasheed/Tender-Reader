"""Decide whether a PDF page's text layer can be trusted.

Docling's own check finds unmapped and shifted fonts. It has no check for Arabic
stored back to front, so that is added here.
"""

import re
import unicodedata

from docling.utils.text_quality import is_broken_text_layer

MIN_TEXT = 20  # characters; below this a page has no useful text layer
_ARABIC_WORD = re.compile(r"[\u0621-\u064A]+")
_MARKS = re.compile(r"[\u0640\u064B-\u065F\u0670]")  # tatweel and diacritics
_MIN_WORDS = 8
_DIRECTION_MARKS = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")  # invisible
_LEADING_PERCENT = re.compile(r"(?<![\d%.,])%(\d+(?:[.,]\d+)*)(?![\d%])")


def clean_text(text: str) -> str:
    """Repair what a PDF stores differently from how it reads, without changing meaning.

    Arabic presentation forms become normal letters, invisible direction
    marks go, and the "%5" that Arabic
    PDFs give for a printed 5% becomes "5%".
    """
    text = _DIRECTION_MARKS.sub("", text)
    text = "".join(
        unicodedata.normalize("NFKC", ch) if "\ufb50" <= ch <= "\ufdff" or "\ufe70" <= ch <= "\ufefc" else ch
        for ch in text
    )
    if _ARABIC_WORD.search(text):
        text = _LEADING_PERCENT.sub(r"\1%", text)
    return text


def arabic_problem(text: str) -> str:
    """Return why the Arabic in this text is unusable, or an empty string."""
    words = _ARABIC_WORD.findall(_MARKS.sub("", clean_text(text)))
    if len(words) < _MIN_WORDS:
        return ""

    # "ال" opens a large share of Arabic words, and taa marbuta and alef maqsura
    # only ever close one. Stored back to front, both signs swap sides.
    forward = sum(w.startswith("ال") and len(w) > 3 for w in words)
    forward += sum(w[-1] in "ةى" for w in words if len(w) > 1)
    backward = sum(w.endswith("لا") and len(w) > 3 for w in words)
    backward += sum(w[0] in "ةى" for w in words if len(w) > 1)
    if backward >= 3 and backward > forward:
        return "Arabic text is stored back to front"

    # Lone letters are rare in Arabic (mainly "و"), so many of them mean broken words.
    lone = sum(len(w) == 1 and w != "و" for w in words)
    if lone > 0.3 * len(words):
        return "Arabic words are broken into single letters"
    return ""


def text_layer_problem(text: str) -> str:
    """Return a plain reason why a text layer is bad, or an empty string if it is good."""
    if len("".join(text.split())) < MIN_TEXT:
        return "no text layer"
    if is_broken_text_layer(text):
        return "garbled text layer"
    return arabic_problem(text)
