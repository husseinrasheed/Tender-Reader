"""Docling's PDF parser with Arabic words put in reading order.

Docling builds table cells from single words, in the order the PDF draws them.
Many programs draw Arabic from left to right, which gives "مركزي تكييف وحدة"
instead of "وحدة تكييف مركزي". Whole lines are already right in Docling, so only
the word list is reordered here.
"""

import unicodedata
from collections.abc import Iterator

from docling.backend.docling_parse_backend import (
    ThreadedDoclingParseDocumentBackend,
    ThreadedDoclingParsePageBackend,
)
from docling_core.types.doc.page import SegmentedPdfPage, TextCell


def is_arabic(text: str) -> bool:
    return any(unicodedata.bidirectional(ch) == "AL" for ch in text)


def _is_latin(text: str) -> bool:
    return any(unicodedata.bidirectional(ch) == "L" for ch in text)


def in_reading_order(words: list[TextCell]) -> list[TextCell]:
    """Sort a page's words by line, and right to left inside Arabic text."""
    boxed = [(word, word.rect.to_bounding_box()) for word in words]
    boxed.sort(key=lambda pair: pair[1].t + pair[1].b)  # the origin is the top left corner
    lines: list[list] = []
    for word, box in boxed:
        middle = (box.t + box.b) / 2
        if lines and abs(lines[-1][0] - middle) < 0.4 * abs(box.t - box.b):
            lines[-1][1].append((word, box))
        else:
            lines.append([middle, [(word, box)]])

    ordered: list[TextCell] = []
    for _, line in lines:
        line.sort(key=lambda pair: pair[1].l)
        # A gap wider than a space separates columns, which may differ in language.
        parts: list[list] = [[line[0]]]
        for before, after in zip(line, line[1:], strict=False):
            if after[1].l - before[1].r > 0.8 * abs(after[1].t - after[1].b):
                parts.append([])
            parts[-1].append(after)
        texts = [[word for word, _ in part] for part in parts]
        arabic = [any(is_arabic(word.text) for word in part) for part in texts]
        if sum(arabic) * 2 > len(arabic):
            texts.reverse()
            arabic.reverse()
        for part, rtl in zip(texts, arabic, strict=True):
            ordered += _right_to_left(part) if rtl else part
    return ordered


def _right_to_left(words: list[TextCell]) -> list[TextCell]:
    """Reverse the words but keep an English phrase inside them left to right."""
    words = words[::-1]
    result: list[TextCell] = []
    i = 0
    while i < len(words):
        end = i
        if _is_latin(words[i].text):
            for j in range(i + 1, len(words)):
                if is_arabic(words[j].text):
                    break
                if _is_latin(words[j].text):
                    end = j
        result += words[i : end + 1][::-1]
        i = end + 1
    return result


class ArabicPageBackend(ThreadedDoclingParsePageBackend):
    _reordered: SegmentedPdfPage | None = None

    def get_segmented_page(self) -> SegmentedPdfPage | None:
        if self._reordered is None:
            page = super().get_segmented_page()
            if page is not None and any(is_arabic(word.text) for word in page.word_cells):
                page.word_cells = in_reading_order(page.word_cells)
                for index, word in enumerate(page.word_cells):
                    word.index = index
            self._reordered = page
        return self._reordered


class ArabicDocumentBackend(ThreadedDoclingParseDocumentBackend):
    def iter_pages(self) -> Iterator[ArabicPageBackend]:
        for page in super().iter_pages():
            yield ArabicPageBackend(page._result, rendered=page._rendered)
