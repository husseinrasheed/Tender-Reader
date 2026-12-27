"""A cautious guess at how many tokens Claude will count.

Claude's own tokenizer is not public, so this leans towards too many. It works on
characters alone, which keeps it instant and lets partial counts be added up."""

import re

_ASCII_WORDS = re.compile(r"[A-Za-z ]")
_DIGITS = re.compile(r"\d")


def estimate(text: str) -> int:
    letters = len(_ASCII_WORDS.findall(text))
    digits = len(_DIGITS.findall(text))
    others = len(text) - letters - digits  # Arabic, punctuation and line ends
    return -int(-(letters / 3 + digits / 2 + others / 2) // 1)


def cut(text: str, room: int, end: str = " ...") -> str:
    """The start of the text, ending at a word, within `room` tokens."""
    if estimate(text) <= room:
        return text
    room -= estimate(end)
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        low, high = (middle, high) if estimate(text[:middle]) <= room else (low, middle - 1)
    kept = text[:low]
    return (kept.rsplit(None, 1)[0] if len(kept.split()) > 1 else kept) + end
