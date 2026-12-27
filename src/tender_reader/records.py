"""What the reader produces. Everything later (chunks, card, search) is built from this."""

from dataclasses import dataclass, field
from typing import Literal

Method = Literal["text", "ocr", "empty", "failed"]


@dataclass
class PageRecord:
    file: str
    page: int
    method: Method
    # 0 to 1. For OCR pages the engine's own score, for text pages Docling's
    # parse score. None when there is nothing to measure (Office files, email).
    confidence: float | None = None
    # Why the page went to OCR, or why it failed.
    note: str = ""


@dataclass
class Block:
    kind: Literal["heading", "text", "list", "table"]
    page: int
    text: str
    level: int = 0  # headings only, 1 is the top
    rows: list[list[str]] = field(default_factory=list)  # tables only
    header_rows: int = 0  # tables only


@dataclass
class FileResult:
    file: str
    sha256: str
    status: Literal["ok", "partial", "failed"]
    reason: str = ""
    # False when page numbers are not real pages (Word files and emails have none).
    paged: bool = True
    pages: list[PageRecord] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)
    seconds: dict[str, float] = field(default_factory=dict)  # per method, for time estimates
