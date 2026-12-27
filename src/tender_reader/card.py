"""The first tender card. Rules only: it finds lines that look important and quotes them."""

import re
from dataclasses import dataclass, field

from .normalise import normalise
from .store import TenderStore
from .tokens import cut, estimate

_MONTHS = (
    "january|february|march|april|may|june|july|august|september|october|november|december|"
    "jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec|"
    "يناير|فبراير|مارس|ابريل|مايو|يونيو|يوليو|اغسطس|سبتمبر|اكتوبر|نوفمبر|ديسمبر|"
    "كانون ثاني|شباط|اذار|نيسان|ايار|حزيران|تموز|اب|ايلول|تشرين اول|تشرين ثاني|كانون اول|"
    "محرم|صفر|ربيع اول|ربيع ثاني|ربيع اخر|جمادي اولي|جمادي اخره|رجب|شعبان|رمضان|شوال|ذو قعده|ذو حجه"
)


def _plain(words: str) -> str:
    """Normalise the Arabic in a pattern and leave its regular expression signs alone."""
    return re.sub(r"[\u0621-\u065F]+", lambda m: normalise(m[0]), words)


def _any(words: str) -> re.Pattern:
    """Word beginnings, written here in ordinary spelling and matched on normalised text.
    Arabic joins and, with, for to the front of a word."""
    return re.compile(rf"\b[وفبلك]?(?:{_plain(words)})", re.I)


_DATE = re.compile(
    rf"\b\d{{1,2}}\s*[/.\-]\s*\d{{1,2}}\s*[/.\-]\s*\d{{2,4}}\b|\b\d{{4}}\s*[/\-]\s*\d{{1,2}}\s*[/\-]\s*\d{{1,2}}\b|"
    rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:{_plain(_MONTHS)})\b|\b(?:{_plain(_MONTHS)})\s+\d{{1,2}}(?:st|nd|rd|th)?\b",
    re.I,
)
_PERIOD = _any(r"(?:\d+|one|two|three|six|nine|twelve)\W{0,3}(?:\w+\W{1,2})?(?:calendar |working |business )?(?:days?|weeks?|months?|years?|يوم|أيام|أسبوع|أسابيع|شهر|أشهر|شهور|سنة|سنوات)")
_DEADLINE = _any(
    "deadline|submi|clos|no later than|not later than|on or before|due|clarification|quer|bid opening|tender opening|"
    "site visit|pre-?bid|pre-?tender|valid|commence|complet|"
    "آخر موعد|موعد|تسليم|تقديم|إغلاق|فتح|استفسار|أسئلة|زيارة|أقصاه|صلاحية|سريان|انتهاء|بدء|إنجاز"
)
_TIME_TO_FINISH = _any(
    "complet|duration|contract period|time for|valid|deliver|mobili[sz]|"
    "مدة|صلاحية|ساري|إنجاز|توريد|مباشرة"
)
_AMOUNT = _any(
    r"(?:sar|sr|usd|us\$|eur|gbp|aed|jod|jd|kwd|qar|omr|bhd|egp|\$|€|£)\s*\d[\d.]*|"
    r"\d[\d.]*\s*(?:million |thousand |مليون |ألف )?(?:sar|sr|usd|eur|gbp|aed|jod|jd|kwd|qar|omr|bhd|egp|\$|€|£|"
    r"(?:saudi )?riyals?|dinars?|dirhams?|(?:us )?dollars?|euros?|ريال|دينار|درهم|دولار|يورو|جنيه)"
)
_AMOUNT_SYMBOL = re.compile(r"[$€£]\s*\d")
_BOND = _any(
    r"(?:bid|tender|performance|advance payment|payment|maintenance|retention)[\s\-]+(?:bond|security|guarantee|money)|"
    r"bank guarantee|letter of guarantee|retention|ضمان|كفالة|كفالات|تأمين (?:ابتدائي|نهائي|دخول)|محتجزات"
)
_NUMBER = re.compile(r"\d")
_DOCUMENT = _any(
    "certificate|registration|licen[cs]e|power of attorney|bank statement|financial statement|letter of|declaration|"
    "cv|curricul|method statement|programme|catalogue|data ?sheet|reference|compliance|"
    "شهادة|شهادات|سجل|رخصة|ترخيص|وكالة|تفويض|قوائم مالية|كشف|خطاب|إقرار|سابقة|سابقات|خبرات|كتالوج|برنامج زمني|وثيقة|وثائق|مستند"
)
_ASKED = _any(
    "submi|provide|attach|enclose|include|furnish|require|must|shall|accompan|"
    "يقدم|تقديم|يرفق|إرفاق|مطلوب|يجب|يلتزم|تشمل|يتضمن"
)
_DOCUMENT_HEADING = _any(
    r"(?:\W*[\d.]+\W*)?(?:(?:required|submission|supporting|mandatory|tender|bid) (?:documents?|requirements?)|documents? (?:required|to be)|"
    r"(?:المستندات|الوثائق|الأوراق|المرفقات) المطلوبة)"
)
_SENTENCE = re.compile(r"(?<=[.!?؟؛;])\s+(?=\D)|\n+")
_ADDENDUM = _any("addend|amendment|corrigend|circular|clarification no|ملحق|تعديل|توضيح رقم")
KINDS = ("Dates and deadlines", "Bonds and guarantees", "Amounts", "Required documents")
QUOTE = 70  # tokens


@dataclass
class Item:
    file: str
    place: str
    scanned: bool
    quote: str
    what: str = ""  # said by the local model, never with numbers
    addendum: bool = False

    def line(self) -> str:
        return f'- {f"{self.what}: " if self.what else ""}"{cut(self.quote, QUOTE)}" ({"ADDENDUM, " if self.addendum else ""}{self.file}, {self.place}{", check on page" if self.scanned else ""})'


@dataclass
class Card:
    files: list[str] = field(default_factory=list)
    outline: list[str] = field(default_factory=list)
    items: dict[str, list[Item]] = field(default_factory=lambda: {k: [] for k in KINDS})


def is_addendum(file: str, path: list[str]) -> bool:
    """Its content can replace what the other files say."""
    return any(_ADDENDUM.search(normalise(re.sub(r"[_\-]+", " ", name))) for name in [file, *path[:1]])


def kinds_of(sentence: str, heading: str = "") -> list[str]:
    """Which parts of the card a sentence belongs to."""
    text = normalise(sentence)
    found = []
    if (_DATE.search(text) and _DEADLINE.search(text)) or (_PERIOD.search(text) and _TIME_TO_FINISH.search(text)):
        found.append(KINDS[0])
    if _BOND.search(text) and _NUMBER.search(text):
        found.append(KINDS[1])
    if _AMOUNT.search(text) or _AMOUNT_SYMBOL.search(text):
        found.append(KINDS[2])
    if _DOCUMENT_HEADING.search(normalise(heading)) or (_DOCUMENT.search(text) and _ASKED.search(text)):
        found.append(KINDS[3])
    return found


def build(store: TenderStore) -> Card:
    card = Card()
    seen: set[tuple[str, str]] = set()
    for file in store.overview():
        note = f": NOT READ. {file.reason}" if file.status == "failed" else ""
        if not note:
            size = f"{file.pages} page{'s' * (file.pages != 1)}" if file.paged else "no page numbers"
            note = f" ({size}{f', {file.scanned} scanned' if file.scanned else ''})" + (f" {file.reason}" if file.reason else "")
        card.files.append(f"- {file.path}{note}")
    for block in store.blocks():
        if block.kind == "heading":
            card.outline.append(f"{'  ' * min(len(block.path) - 1, 3)}- {cut(block.text, 40)} ({block.file}, {block.place})")
            continue
        for sentence in _SENTENCE.split(block.text):
            sentence = " ".join(sentence.split())
            if len(sentence) < 6:
                continue
            for kind in kinds_of(sentence, block.path[-1] if block.path else ""):
                key = (kind, normalise(sentence))
                if key not in seen:
                    seen.add(key)
                    card.items[kind].append(Item(block.file, block.place, block.scanned, sentence, addendum=is_addendum(block.file, block.path)))
    for kind, items in card.items.items():
        # What an addendum says comes first. After that, a real date says more than "within 15 days".
        items.sort(key=lambda item: (not item.addendum, kind == KINDS[0] and not _DATE.search(normalise(item.quote))))
    return card


def render(card: Card, room: int, written: dict[str, list[Item]] | None = None) -> str:
    """The whole card, or as much of every part as fits. `written` comes from the local model."""
    written = written or {}
    parts = [(title, [i.line() for i in items]) for title, items in written.items()]
    parts.append(("Files", card.files))
    said = {normalise(i.quote) for items in written.values() for i in items}
    for kind, items in card.items.items():
        title = f"{kind}, found by rules" if said else kind
        parts.append((title, [i.line() for i in items if normalise(i.quote) not in said]))
    parts.append(("Headings", card.outline))
    parts = [(title, lines) for title, lines in parts if lines]
    if not parts:
        return ""
    shown = [0] * len(parts)
    # A title and the "more" line are paid for first, so what is added always fits.
    left = room - sum(estimate(f"{title}\n- {len(lines)} more: use search_tender\n\n") for title, lines in parts)
    # One line for each part in turn. No long part can push out another.
    moving = True
    while moving:
        moving = False
        for i, (_, lines) in enumerate(parts):
            if shown[i] < len(lines) and (cost := estimate(lines[shown[i]] + "\n")) <= left:
                left -= cost
                shown[i] += 1
                moving = True
    out = []
    for (title, lines), count in zip(parts, shown, strict=True):
        more = [f"- {len(lines) - count} more: use search_tender"] if count < len(lines) else []
        out.append("\n".join([title, *lines[:count], *more]))
    return "\n\n".join(out)
