"""What Claude can ask for. Every answer has a hard size limit and names one tender."""

import base64
import io
import re
import threading
import time
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path

from . import writer
from .card import build, render
from .models import Embedder, Reranker
from .normalise import match_query, normalise
from .search import search
from .settings import Settings
from .store import Hit, Note, StoredBlock, TenderStore, closest, place
from .tokens import cut, estimate

SCAN_WARNING = "Scanned page. Check numbers, dates, prices and product names with view_page before using them."
OVERVIEW = 1500
SEARCH = {1: 1500, 2: 1500, 3: 1500, 4: 2000, 5: 2500}
SECTION = 4000
SUMMARY = 1200  # leaves room in the overview for what is said around it
REQUIREMENTS = 20000
SAVED_REQUIREMENTS = "saved requirements"  # read back through read_section
IMAGE_SIDE = 1568  # pixels; Claude scales down anything longer
IMAGE_BYTES = 700_000  # Claude Desktop refuses tool results over 1 MB, and base64 adds a third
IMAGES = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")


QUIET = 10  # seconds after a search in which the local model stays silent, since more often follow


class ToolProblem(Exception):
    """Something Claude can put right. The message is shown to it."""


class Tools:
    names = (
        "list_tenders", "tender_overview", "search_tender", "read_section", "view_page", "save_summary", "save_requirements",
    )

    def __init__(self, embedder: Embedder, reranker: Reranker | None = None, pending: Callable[[], Iterable[str]] = tuple):
        self._pending = pending  # tenders with changes that are not in the index yet
        self.embedder = embedder
        self._reranker = reranker
        self._searching = threading.Lock()  # one at a time: two at once are slower for both
        self._searched = float("-inf")

    def searching(self) -> bool:
        return self._searching.locked() or time.monotonic() - self._searched < QUIET

    def list_tenders(self) -> str:
        pending, lines, model = set(self._pending()), [], Settings.load().card_model
        records = {r.name: r for r in TenderStore.records() if not r.gone}
        for name in sorted(records | dict.fromkeys(pending)):
            if name in records and records[name].ready:
                status = "ready to search"
                if name in pending:
                    status += ", new changes are being read"
                elif model and not records[name].card:
                    status += ", the card is still being written"
            else:
                status = "being prepared"
            lines.append(f"- {name}: {status}")
        return "\n".join(lines) or "No tenders yet. Each folder inside the Tenders folder becomes one tender."

    def _open(self, tender: str) -> "_opened":
        return _opened(tender, self._pending())

    def _unfinished(self, store: TenderStore) -> str:
        if not store.meta("ready"):
            return "Still being prepared, so files may be missing."
        if store.meta("name") in self._pending():
            return "Files in this tender changed just now. The changes are not included yet."
        return ""

    def tender_overview(self, tender: str) -> str:
        with self._open(tender) as store:
            name, notes = store.meta("name"), store.notes()
            top = [f"Tender: {name}"]
            if unfinished := self._unfinished(store):
                top.append(unfinished)
            if "requirements" in notes:
                top.append(f'Requirements were saved {notes["requirements"].saved}. Read them with '
                           f'read_section(file="{SAVED_REQUIREMENTS}", heading="").')
                top += _changes(store, notes["requirements"], "requirements")
            if "summary" in notes:
                top.append(f"Summary saved by Claude {notes['summary'].saved}.")
                top += _changes(store, notes["summary"], "summary")
                top += [f"Not read: {f.path}. {f.reason}" for f in store.overview() if f.status == "failed"]
                # The summary comes first, long lists of files after it lose their end.
                body = _document(notes["summary"].text)
                head = cut("\n".join(top), OVERVIEW - estimate(body) - 2)
                return f"{head}\n\n{body}"
            written = writer.written(store)
            if model := Settings.load().card_model:
                if not store.meta("card"):
                    top.append("The local model is still writing its part of this card. This is what is there so far.")
                elif store.meta("card_for") != writer.mark(store.meta("signature"), model):
                    top.append("Files changed. The local model is bringing its part of this card up to date.")
            made = "a small local model and simple rules. Both miss things" if any(written.values()) else "simple rules that miss things"
            top.append(f'UNVERIFIED card, made by {made}. "check on page" marks scanned pages: '
                       "use view_page there. No summary is saved yet.")
            card = build(store)
            if any(i.addendum for items in [*written.values(), *card.items.values()] for i in items):
                top.append("Items marked ADDENDUM can replace what other files say. Never give the older value as the valid one.")
            head = cut("\n".join(top), 500)
            room = OVERVIEW - estimate(head) - estimate(_document("")) - 4
            return f"{head}\n\n{_document(render(card, room, written))}"

    def search_tender(self, tender: str, query: str, limit: int = 3) -> str:
        if not query.strip():
            raise ToolProblem("The query is empty.")
        limit = min(max(int(limit), 1), 5)
        with self._open(tender) as store:
            with self._searching:
                try:
                    hits = search(store, query, self.embedder, self._active_reranker(), limit)
                finally:
                    self._searched = time.monotonic()
            unfinished = self._unfinished(store)
        if not hits:
            return f"Nothing found. {unfinished}".strip()
        heads = [_hit_head(number, hit) for number, hit in enumerate(hits, start=1)]
        note = f"{unfinished}\n\n" if unfinished else ""
        fixed = sum(estimate(h) + estimate(_document("")) + 4 for h in heads) + estimate(note)
        rooms = _share([estimate(_inert(h.text)) for h in hits], SEARCH[limit] - fixed)
        return note + "\n\n".join(
            f"{head}\n{_document(excerpt(hit.text, query, room, hit.kind == 'table'))}"
            for head, hit, room in zip(heads, hits, rooms, strict=True)
        )

    def read_section(self, tender: str, file: str, heading: str, part: int = 1) -> str:
        with self._open(tender) as store:
            name = store.meta("name")
            if normalise(file).strip() == normalise(SAVED_REQUIREMENTS):
                note = store.notes().get("requirements")
                if note is None:
                    raise ToolProblem("No requirements are saved for this tender.")
                title, scanned = f"{name} > {SAVED_REQUIREMENTS} ({note.saved})", False
                parts = _parts([(None, line) for line in note.text.split("\n")], SECTION - estimate(title) - 60)
            else:
                file = _file(store, file)
                blocks = store.blocks(file)
                if not blocks:
                    raise ToolProblem(f"Nothing could be read from {file}.")
                path, blocks = _section(blocks, heading)
                title = " > ".join([name, file, *([cut(" > ".join(path), 150)] if path else [])])
                scanned = any(b.scanned for b in blocks)
                room = SECTION - estimate(title) - estimate(SCAN_WARNING) - 60
                parts = _parts(_lines(blocks), room)
        if not 1 <= part <= len(parts):
            raise ToolProblem(f"This section has {len(parts)} part{'s' * (len(parts) != 1)}.")
        head = [f"{title} (part {part} of {len(parts)})"]
        if scanned:
            head.append(SCAN_WARNING)
        return "\n".join(head) + "\n" + _document(parts[part - 1])

    def view_page(self, tender: str, file: str, page: int) -> dict[str, str]:
        with self._open(tender) as store:
            file = _file(store, file)
            path = Path(store.meta("folder")) / file
        suffix = path.suffix.lower()
        if suffix != ".pdf" and suffix not in IMAGES:
            raise ToolProblem(f"Only PDF and image files can be shown as a picture. Read {file} with read_section.")
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            raise ToolProblem(f"{file} is no longer in the tender folder.") from None
        except OSError:
            raise ToolProblem(f"{file} cannot be opened now. Another program may be using it.") from None
        image, kind = _page_image(data, suffix, int(page), file)
        return {"image": base64.b64encode(image).decode(), "type": kind, "text": f"{file}, {place(int(page), True)}"}

    def save_summary(self, tender: str, text: str) -> str:
        return self._save(tender, "summary", text, SUMMARY)

    def save_requirements(self, tender: str, text: str) -> str:
        return self._save(tender, "requirements", text, REQUIREMENTS)

    def _save(self, tender: str, kind: str, text: str, limit: int) -> str:
        text = text.strip()
        if not text:
            raise ToolProblem("The text is empty.")
        if (size := estimate(text)) > limit:
            raise ToolProblem(f"Too long: about {size} tokens and the limit is {limit}. Shorten it and save again.")
        with self._open(tender) as store:
            replaced = kind in store.notes()
            store.save_note(kind, Note(text, datetime.now().strftime("%Y-%m-%d %H:%M"), store.files()))
            return f"Saved the {kind} of {store.meta('name')}{', replacing the earlier one' if replaced else ''}."

    def _active_reranker(self) -> Reranker | None:
        if not Settings.load().reranker:
            return None
        if self._reranker is None:
            self._reranker = Reranker()
        return self._reranker


# ---- finding the tender, the file and the section --------------------------


class _opened:
    """The one tender with this name. Never a guess: a wrong name gets the closest ones."""

    def __init__(self, tender: str, pending: Iterable[str] = ()):
        tenders = TenderStore.all()
        same = [n for n in tenders if n == tender] or [n for n in tenders if normalise(n).strip() == normalise(tender).strip()]
        if not same and tender in pending:
            raise ToolProblem(f"{tender} was found but is not prepared yet. Try again in a few minutes.")
        if len(same) != 1:
            names = same or closest(tender, tenders)
            hint = f"Closest names: {', '.join(names)}." if names else "Call list_tenders for the names."
            raise ToolProblem(f'No tender is called "{cut(tender, 40)}". {hint}')
        self.store = TenderStore(tenders[same[0]])

    def __enter__(self) -> TenderStore:
        return self.store

    def __exit__(self, *_) -> None:
        self.store.close()


def _file(store: TenderStore, wanted: str) -> str:
    files = list(store.files())
    if wanted in files:
        return wanted
    key = normalise(wanted.replace("\\", "/")).strip()
    same = [f for f in files if normalise(f) == key] or [f for f in files if normalise(f.rsplit("/", 1)[-1]) == key]
    if len(same) == 1:
        return same[0]
    names = same[:5] or closest(wanted, files)
    hint = f"Closest names: {', '.join(names)}." if names else "tender_overview lists the files."
    raise ToolProblem(f'No single file is called "{cut(wanted, 60)}". {hint}')


def _path_key(path: Iterable[str]) -> str:
    return " > ".join(" ".join(normalise(h).split()) for h in path)


def _section(blocks: list[StoredBlock], heading: str) -> tuple[list[str], list[StoredBlock]]:
    """The heading and all below it. An empty heading means the whole file."""
    wanted = " ".join(normalise(heading).split())
    if not wanted:
        return [], blocks
    paths = {_path_key(b.path): b.path for b in blocks if b.path}
    # Search results shorten very long headings, so both forms are accepted.
    keys = {key: (key, _path_key(h if len(h) <= 160 else h[:157] + "..." for h in path)) for key, path in paths.items()}
    found = [k for k, forms in keys.items() if any(f == wanted or f.endswith(" > " + wanted) for f in forms)]
    if not found:
        found = [k for k, path in paths.items() if wanted in _path_key(path[-1:])]
    if not found:
        names = list(dict.fromkeys(path[-1] for path in paths.values()))
        near = closest(heading, names)
        hint = f"{'Closest headings' if near else 'Its headings start with'}: {'; '.join(cut(n, 60) for n in near or names[:8])}."
        raise ToolProblem(f"No such heading in this file. {hint if names else 'It has no headings. Use an empty heading to read it.'}")
    if len(found) > 1:
        choices = "\n".join(f"- {cut(' > '.join(paths[k]), 90)}" for k in found[:8])
        raise ToolProblem(f"Several headings match. Call again with one of these:\n{choices}")
    path = paths[found[0]]
    return path, [b for b in blocks if b.path[: len(path)] == path]


# ---- text that fits --------------------------------------------------------


def _inert(text: str) -> str:
    """A file cannot close the marks that say where its text ends."""
    return re.sub(r"<(\s*/?\s*tender_text)", r"‹\1", text, flags=re.I)


def _document(text: str) -> str:
    return f"<tender_text>\n{_inert(text)}\n</tender_text>"


def _hit_head(number: int, hit: Hit) -> str:
    where = [cut(hit.file, 60), *([cut(" > ".join(hit.path), 110)] if hit.path else []), place(hit.page, hit.paged)]
    return f"{number}. {' > '.join(where)}" + (f"\n{SCAN_WARNING}" if hit.scanned else "")


def _share(sizes: list[int], room: int) -> list[int]:
    """Short texts are given whole, long ones divide what is left."""
    rooms = [0] * len(sizes)
    left = room
    order = sorted(range(len(sizes)), key=sizes.__getitem__)
    for done, i in enumerate(order):
        rooms[i] = min(sizes[i], left // (len(order) - done))
        left -= rooms[i]
    return rooms


def excerpt(text: str, question: str, room: int, table: bool = False) -> str:
    """The text, or the stretch of it that holds the most words of the question."""
    text = _inert(text)
    if estimate(text) <= room:
        return text
    lines = text.split("\n")
    header = ""
    if table and len(lines) > 2 and estimate(lines[0]) < room // 3:
        header, lines = lines[0] + "\n", lines[1:]
    marks = estimate("... [...]\n[...]")
    room -= estimate(header) + marks
    pieces = [s for line in lines for s in ([line] if table else re.split(r"(?<=[.!?؟؛;])\s+", line))]
    words = [w.strip('"') for w in match_query(question).split(" OR ")]
    found = [{w for w in words if w in normalise(p)} for p in pieces]
    best, best_score = (0, 1), -1
    for start in range(len(pieces)):
        end, used, score = start, 0, set()
        while end < len(pieces) and used + estimate(pieces[end] + "\n") <= room:
            used += estimate(pieces[end] + "\n")
            score |= found[end]
            end += 1
        end = max(end, start + 1)
        if len(score | found[start]) > best_score:
            best, best_score = (start, end), len(score | found[start])
    start, end = best
    body = cut("\n".join(pieces[start:end]), room)
    return header + ("[...]\n" if start else "") + body + ("\n[...]" if end < len(pieces) else "")


def _lines(blocks: list[StoredBlock]) -> list[tuple[str | None, str]]:
    """(table header to repeat, line) for everything in a section."""
    lines: list[tuple[str | None, str]] = []
    page = None
    for block in blocks:
        if block.paged and block.page != page:
            page = block.page
            lines.append((None, f"[page {page}{', scanned' if block.scanned else ''}]"))
        if block.kind == "heading":
            lines.append((None, f"{'#' * min(len(block.path), 6)} {block.text}"))
        elif block.kind == "table":
            first, *rows = block.text.split("\n")
            header = first if not re.search(r"\d", first) and estimate(first) < 300 else None
            lines += [(None, first), *((header, row) for row in rows)]
        else:
            lines += [(None, line) for line in block.text.split("\n")]
    return lines


def _parts(lines: list[tuple[str | None, str]], room: int) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    used = 0
    page = ""
    for header, line in lines:
        for piece in _split_line(_inert(line), room - 400):
            cost = estimate(piece + "\n")
            if current and used + cost > room:
                parts.append("\n".join(current))
                current = [t for t in (page, header) if t and t != piece]
                used = sum(estimate(t + "\n") for t in current)
            current.append(piece)
            used += cost
            if piece.startswith("[page "):
                page = piece
    return [*parts, "\n".join(current)]


def _split_line(line: str, room: int) -> list[str]:
    pieces = []
    while estimate(line) > room:
        piece = cut(line, room, end="")
        pieces.append(piece)
        line = line[len(piece) :].lstrip()
    return [*pieces, line]


# ---- notes -----------------------------------------------------------------


def _changes(store: TenderStore, note: Note, what: str) -> list[str]:
    now = store.files()
    changed = [p for p, digest in now.items() if note.files.get(p) != digest and digest not in note.files.values()]
    gone = [p for p, digest in note.files.items() if p not in now and digest not in now.values()]
    lines = []
    if changed:
        lines.append(f"New or changed since the {what}, so it may be out of date: {', '.join(changed)}")
    if gone:
        lines.append(f"Removed since the {what}: {', '.join(gone)}")
    return lines


# ---- pages as pictures -----------------------------------------------------


def _page_image(data: bytes, suffix: str, page: int, file: str) -> tuple[bytes, str]:
    import pypdfium2 as pdfium
    from docling.utils.locks import pypdfium2_lock
    from PIL import Image, ImageOps

    def check(total: int) -> None:
        if not 1 <= page <= total:
            raise ToolProblem(f"{file} has {total} page{'s' * (total != 1)}.")

    try:
        if suffix == ".pdf":
            with pypdfium2_lock, pdfium.PdfDocument(data) as document:  # PDFium allows one user at a time
                check(len(document))
                sheet = document[page - 1]
                image = sheet.render(scale=IMAGE_SIDE / max(sheet.get_size())).to_pil().convert("RGB")
        else:
            with Image.open(io.BytesIO(data)) as source:
                check(getattr(source, "n_frames", 1))
                source.seek(page - 1)
                image = ImageOps.exif_transpose(source).convert("RGB")
    except ToolProblem:
        raise
    except Exception as error:
        raise ToolProblem(f"Page {page} of {file} cannot be shown. The file may be locked or damaged.") from error
    image.thumbnail((IMAGE_SIDE, IMAGE_SIDE))
    out = io.BytesIO()
    image.save(out, "PNG", optimize=True)
    if len(out.getvalue()) <= IMAGE_BYTES:
        return out.getvalue(), "image/png"
    for quality in (90, 80, 65, 50, 30):
        out = io.BytesIO()
        image.save(out, "JPEG", quality=quality)
        if len(out.getvalue()) <= IMAGE_BYTES:
            break
    return out.getvalue(), "image/jpeg"
