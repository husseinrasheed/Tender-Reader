"""Text as the keyword search sees it. Never shown to anyone."""

import re

_MARKS = re.compile(r"[\u0640\u064B-\u065F\u0670]")  # tatweel and diacritics
_LETTERS = str.maketrans("أإآٱىة٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫٬", "اااايه01234567890123456789.,")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
# "the", alone or joined to and/with/like/for. "الضمان" must find "ضمان".
_ARTICLE = re.compile(r"\b(?:[وفبك]?ال|ولل|لل)(?=[\u0621-\u064A]{3})")

# Words that carry no subject. Kept in the index, left out of questions.
_FILLER = """
a an and any are as at be been but by can could did do does for from had has have how if in into is it its
may me might must my no not of on or our shall should so than that the their them then there these they this
to us was we were what when where which who whom whose why will with would you your
""".split()
_FILLER_ARABIC = """
هل ما ماذا متى أين كيف كم من في على إلى عن مع أن إن أو أم ثم قد لا لم لن هو هي هم هذا هذه ذلك تلك التي الذي
الذين كل أي كان كانت يكون تكون يتم تم نحن لنا علينا لدينا إذا حتى بعد قبل عند بين و
""".split()


def normalise(text: str) -> str:
    text = _MARKS.sub("", text).translate(_LETTERS)
    return _ARTICLE.sub("", _THOUSANDS.sub("", text)).lower()


_IGNORED = frozenset(_FILLER) | {normalise(w) for w in _FILLER_ARABIC}


def match_query(question: str) -> str:
    """An FTS5 query for any of the question's words. Quotes keep user text harmless."""
    words = [w.strip("?؟!.,;:،؛()[]«»'").replace('"', "") for w in normalise(question).split()]
    words = dict.fromkeys(w for w in words if any(ch.isalnum() for ch in w))
    # A question made only of filler is still searched for.
    words = [w for w in words if w not in _IGNORED] or words
    return " OR ".join(f'"{w}"' for w in words)
