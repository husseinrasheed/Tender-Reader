"""Cut a file into pieces for search, each with the headings it stands under."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from .records import Block, FileResult

TARGET = 350  # tokens of text per chunk
OVERLAP = 40  # tokens repeated from the chunk before, within one page and section
WHOLE_TABLE = 400  # a table up to this size is never split
PATH_TOKENS = 80  # room for headings, so that nothing passes the models' 512 limit
HARD_LIMIT = 450  # a single table row or sentence longer than this is cut by words

Count = Callable[[str], int]

# Docling's heading levels for PDFs depend on the pages it saw together, so the
# rank comes from the heading's own numbering. A lower rank is higher up.
_RANKS = [
    (1, re.compile(r"(?:part|book|volume|annex|appendix|schedule|division)\b|(?:الباب|الجزء|القسم|ملحق|الملحق)\s", re.I)),
    (2, re.compile(r"(?:chapter|section|article|clause)\s+[\divxa-z]+\b|(?:الفصل|المادة|البند)\s", re.I)),
    (3, re.compile(r"(?:أولا|ثانيا|ثالثا|رابعا|خامسا|سادسا|سابعا|ثامنا|تاسعا|عاشرا|حادي عشر|ثاني عشر)\s*[:.\-–]")),
]
_DECIMAL = re.compile(r"[(]?([\d٠-٩]{1,3}(?:[.][\d٠-٩]{1,3})*)\s*[.):\-–/]?\s+\D")
_LETTER = re.compile(r"[(]?(?:[A-Za-z]|[أ-ي])\s*[.)\-]\s")
_PLAIN = 20  # a heading without a number belongs under the numbered one before it
_DIACRITICS = re.compile(r"[\u064B-\u065F]")
_SENTENCE = re.compile(r"(?<=[.!?؟؛;])\s+|\n+")


@dataclass
class Chunk:
    page: int
    kind: str  # text or table
    path: list[str]  # headings only; tender, file and page are known separately
    text: str


@dataclass
class _Open:
    page: int = 0
    parts: list[str] = field(default_factory=list)
    size: int = 0
    repeated: bool = False  # holds nothing but the overlap


def heading_rank(text: str) -> int:
    text = _DIACRITICS.sub("", text).strip()
    for rank, pattern in _RANKS:
        if pattern.match(text):
            return rank
    if number := _DECIMAL.match(text):
        return 4 + number[1].count(".")
    return 12 if _LETTER.match(text) else _PLAIN


def sections(result: FileResult) -> list[tuple[Block, list[str]]]:
    """Every block with the headings above it. A heading's own path ends with itself."""
    # Word and PowerPoint files carry real heading levels. PDFs do not.
    trusted = not result.file.lower().endswith((".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"))
    stack: list[tuple[int, str]] = []
    out = []
    for position, block in enumerate(result.blocks):
        if block.kind == "heading":
            rank = block.level if trusted else heading_rank(block.text)
            if not trusted and position == 0 and rank == _PLAIN:
                rank = 0  # the document's title stays above everything
            while stack and stack[-1][0] >= rank:
                stack.pop()
            stack.append((rank, " ".join(block.text.split())))
        out.append((block, [text for _, text in stack]))
    return out


def make_chunks(result: FileResult, count: Count) -> list[Chunk]:
    chunks: list[Chunk] = []
    path: list[str] = []
    current = _Open()
    bare: Block | None = None  # a heading that has had no text yet

    def flush(overlap: bool = False) -> None:
        nonlocal current
        old, current = current, _Open()
        if not old.parts or old.repeated:
            return
        chunks.append(Chunk(old.page, "text", path, "\n".join(old.parts)))
        if overlap:
            tail: list[str] = []
            for part in reversed(old.parts):
                if count("\n".join([part, *tail])) > OVERLAP:
                    break
                tail.insert(0, part)
            if tail:
                current = _Open(old.page, tail, count("\n".join(tail)), repeated=True)

    def close_bare(depth: int) -> None:
        """Keep a heading that has neither text nor a heading below it."""
        nonlocal bare
        if bare is not None and depth <= len(path):
            chunks.append(Chunk(bare.page, "text", path[:-1], bare.text))
        bare = None

    for block, block_path in sections(result):
        if block.kind == "heading":
            flush()
            close_bare(len(block_path))
            path, bare = _fit_path(block_path, count), block
            continue
        bare = None
        if block.kind == "table":
            flush()
            for text in _split_table(block, count):
                chunks.append(Chunk(block.page, "table", path, text))
            continue
        for part in _pieces(block.text, count):
            size = count(part)
            if current.parts and current.page != block.page:
                flush()  # one chunk, one page: the page shown is always exact
            if current.parts and not current.repeated and current.size + size > TARGET:
                flush(overlap=True)
            current.page = block.page
            current.parts.append(part)
            current.size += size
            current.repeated = False
    flush()
    close_bare(0)
    return chunks


def _fit_path(path: list[str], count: Count) -> list[str]:
    """Shorten the headings when they would push the text out of the model's view."""
    path = [h if len(h) <= 160 else h[:157] + "..." for h in path]
    while len(path) > 1 and count(" > ".join(path)) > PATH_TOKENS:
        path = path[1:]  # the closest heading says the most
    return path


def _pieces(text: str, count: Count) -> list[str]:
    """The text itself when it fits, else its sentences, else runs of words."""
    if count(text) <= TARGET:
        return [text]
    return [cut for sentence in _SENTENCE.split(text) if sentence.strip() for cut in _by_words(sentence.strip(), count)]


def _by_words(text: str, count: Count) -> list[str]:
    if count(text) <= TARGET:
        return [text]
    pieces, words = [], []
    for word in text.split():
        words.append(word)
        if len(words) % 20 == 0 and count(" ".join(words)) > TARGET - 80:
            pieces.append(" ".join(words))
            words = []
    return pieces + ([" ".join(words)] if words else [])


def _row(cells: list[str]) -> str:
    # A cell merged across the whole row comes repeated.
    return cells[0] if len(set(cells)) == 1 else " | ".join(cells)


def _split_table(block: Block, count: Count) -> list[str]:
    rows = [_row(r) for r in block.rows if any(r)]
    if not rows:
        return []
    whole = "\n".join(rows)
    if count(whole) <= WHOLE_TABLE:
        return [whole]
    top = block.header_rows
    if not top and not any(ch.isdigit() for ch in rows[0]):
        top = 1  # Docling saw no header, but the first row has no numbers
    header = "\n".join(rows[:top])
    room = count(header)
    if room > TARGET // 2:
        header, room, top = "", 0, 0  # a "header" this long is not one
    pieces, body, size = [], [], room
    for row in rows[top:]:
        for part in [row] if room + count(row) <= HARD_LIMIT else _by_words(row, count):
            length = count(part)
            if body and size + length > TARGET:
                pieces.append("\n".join([header, *body] if header else body))
                body, size = [], room
            body.append(part)
            size += length
    if body:
        pieces.append("\n".join([header, *body] if header else body))
    return pieces
