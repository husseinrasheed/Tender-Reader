"""Keeps the index in line with the Tenders folder while the service runs.

It looks every few seconds instead of asking Windows for change events: events get
lost on OneDrive and network folders, and a tender must sit still for 30 seconds anyway."""

import errno
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path

from . import ollama, writer
from .files import Listing, root_content, signature
from .indexer import Changes, Indexer
from .paths import tenders_dir
from .models import Embedder
from .progress import Speeds, Work
from .reader import SetupError, sha256
from .settings import Settings
from .store import Record, TenderStore

log = logging.getLogger(__name__)

EVERY = 5  # seconds between looks
SETTLED = 30  # seconds without any change before work starts
RETRY_FIRST, RETRY_LAST = 60, 3600  # seconds; doubled after every failure
CARD_LIMIT = 20 * 60  # seconds of model time for one card
CARD_AGAIN = 30 * 60  # seconds until Ollama is tried again
KEEP_DAYS = 30  # how long the index and notes of a deleted tender are kept


class Stopped(BaseException):
    """Ends the work when the service stops. Not an Exception, so that no file is blamed for it."""


class _Wait(Exception):
    """Gives up a model call for now. The same call is made again later."""


class _TooSlow(Exception):
    pass


class Watcher:
    def __init__(self, indexer: Callable[[], Indexer], embedder: str, notify: Callable[[str], None],
                 root: Callable[[], Path] = tenders_dir, clock: Callable[[], float] = time.monotonic,
                 searcher: Embedder | None = None, searching: Callable[[], bool] = lambda: False):
        self._searcher = searcher  # finds the passages for the card
        self._searching = searching
        self._card = ""  # the tender whose card is being written
        self._card_done = 0  # parts of it that are finished
        self._card_began: float | None = None  # when the running call began
        self._card_spent: dict[str, float] = {}  # tender: seconds of model time
        self._card_later: dict[str, float] = {}  # tender: not before
        self._card_retry: set[str] = set()  # tenders whose card the user wants tried again
        # A part that a search already interrupted once. The next time it is finished, or a long chat
        # would keep every card from ever being done. Searches stay quick enough beside it.
        self._card_firm: tuple[str, str] | None = None
        self._loaded = ""  # the model Ollama holds in memory for us
        self._make_indexer = indexer  # loading the reading models is slow, so only when there is work
        self._indexer: Indexer | None = None
        self._embedder = embedder
        self._notify = notify
        self._root = root
        self._clock = clock
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._found: dict[str, Listing] = {}
        self._since: dict[object, tuple[str, float]] = {}  # tender or loose file: how it looked, since when
        self._retry: dict[str, tuple[float, float]] = {}  # tender: not before, last wait
        self._told: set[str] = set()
        self._current = ""
        self._looked = float("-inf")
        self._pause = threading.Event()
        self._again: set[str] = set()  # tenders whose failed files the user wants tried again
        self._records: dict[str, Record] = {}
        self._work: Work | None = None
        self.pending: frozenset[str] = frozenset()  # tenders with changes that are not in the index yet

    # ---- running ----------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="watcher", daemon=True)
        self._thread.start()

    def stop(self, wait: float = 20) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(wait)

    def _run(self) -> None:
        while not self._stop.is_set():
            worked = None
            try:
                worked = self.tick()
            except Stopped:
                break
            except Exception:
                log.exception("The watcher had a problem and will go on")
            if not worked:
                self._stop.wait(EVERY)
        self._unload()

    def tick(self) -> str | None:
        """Look once and prepare one tender if one is due. Returns its name."""
        self.look()
        if self._pause.is_set():
            return None
        if name := self._due():
            self._prepare(name)
            self.look()
            return name
        return self._write_card()

    def _due(self) -> str | None:
        now = self._clock()
        for name in sorted(self.pending):
            if name in self._again or now - self._since[name][1] >= SETTLED and now >= self._retry.get(name, (0, 0))[0]:
                return name
        return None

    # ---- the card --------------------------------------------------------

    def _model(self) -> str:
        return Settings.load().card_model if self._searcher else ""

    def _wants_card(self, record: Record, model: str) -> bool:
        if not record.ready or record.name in self.pending:
            return False
        if record.name in self._card_retry or not record.card or record.card_for != writer.mark(record.signature, model):
            return True
        # Basic only because Ollama was not there. "Never" survives a restart, the waiting time does not.
        return record.card == "basic" and record.card_again == "yes"

    def _held(self, searches: bool = True) -> str:
        """Why no model call may run now."""
        if self._pause.is_set():
            return "Paused"
        if searches and self._searching():
            return "Waiting while a search is running"
        if ollama.low_battery():
            return "Waiting until the laptop is charging"
        return ""

    def _write_card(self) -> str | None:
        """One call for one card. New files and searches go first, so there is never more than that at once."""
        model = self._model()
        if self._loaded and self._loaded != model:
            self._unload()
        if not model:
            return None
        now = self._clock()
        due = [r for name, r in sorted(self._records.items()) if name in self._found and self._wants_card(r, model)]
        due = [r for r in due if now >= self._card_later.get(r.name, 0)]
        if not due:
            self._unload()
            return None
        if self._held():
            return None
        record = next((r for r in due if r.name == self._card), due[0])
        name, self._card = record.name, record.name
        store = TenderStore(record.path)
        try:
            job = writer.next_topic(store, self._searcher, model)
            if job is None:
                return self._card_finished(store, record, model, "done")
            self._card_done, topic, hits, mark = job
            if hits:
                ollama.check(model)
                self._loaded = model
            self._card_began = began = self._clock()

            def ask(system: str, text: str, schema: dict) -> str:
                return ollama.ask(model, system, text, schema, lambda: self._during_call(name, topic.title, began))

            came, kept = writer.write(store, topic, hits, mark, ask)
            spent = self._clock() - began
            self._card_spent[name] = self._card_spent.get(name, 0) + spent
            log.info("%s: %s written in %.0f seconds, %d of %d items kept", name, topic.title, spent, kept, came)
            if hits:
                speeds = Speeds()
                speeds.add(f"call {model}", 1, spent)
                speeds.save()
            return name
        except _Wait:
            return None
        except _TooSlow:
            return self._card_finished(store, record, model, "basic", "The local model needed more than 20 minutes.")
        except ollama.OllamaProblem as problem:
            return self._card_finished(store, record, model, "basic", str(problem), problem.again)
        finally:
            self._card_began = None
            store.close()

    def _during_call(self, name: str, topic: str, began: float) -> None:
        if self._stop.is_set():
            raise Stopped
        firm = self._card_firm == (name, topic)
        if self._held(searches=not firm):
            if self._searching():
                self._card_firm = (name, topic)
            raise _Wait
        if self._card_spent.get(name, 0) + self._clock() - began > CARD_LIMIT:
            raise _TooSlow
        self._look_again()
        if self._due():
            raise _Wait  # being able to ask comes before the card

    def _card_finished(self, store: TenderStore, record: Record, model: str, card: str, reason: str = "", again: bool = False) -> str:
        first = not record.card
        for key, value in (("card", card), ("card_reason", reason), ("card_again", "yes" if again else ""),
                           ("card_for", writer.mark(record.signature, model))):
            store.set_meta(key, value)
        self._card = ""
        self._card_done = 0
        self._card_spent.pop(record.name, None)
        self._card_retry.discard(record.name)
        if card == "basic":
            log.warning("%s keeps the basic card: %s", record.name, reason)
            self._card_later[record.name] = self._clock() + CARD_AGAIN
        if first:
            self._notify(f"{record.name} is fully done." if card == "done" else f"{record.name} is fully done, with the basic card. {reason}")
        self.look()
        return record.name

    def _unload(self) -> None:
        if self._loaded:
            ollama.unload(self._loaded)
            self._loaded = ""

    def _card_status(self, record: Record | None, name: str, model: str, held: str) -> dict:
        if not model:
            return {"card": "off"}
        each = Speeds().time_for({f"call {model}": 1})
        if name == self._card:
            if self._card_began is not None:
                held = ""  # it runs, whatever happens beside it
            done, began = self._card_done, self._card_began
            running = min(self._clock() - began, each * 0.9) if began is not None and each else 0
            left = None if each is None else max(each * (len(writer.TOPICS) - done) - running, 1.0)
            return {"card": "writing", "card_done": done, "card_parts": len(writer.TOPICS), "card_left": left, "card_held": held}
        # While new files are read, the card is the old one, and nobody knows yet how much of it will change.
        if record and record.card and (name in self.pending or not self._wants_card(record, model) or name in self._card_later):
            return {"card": record.card, "card_reason": record.card_reason}
        left = None if each is None else each * len(writer.TOPICS)
        return {"card": "waiting", "card_done": 0, "card_parts": len(writer.TOPICS), "card_left": left, "card_held": held}

    # ---- the window -------------------------------------------------------

    def pause(self, on: bool) -> None:
        """Takes effect after the pages being read now, a few seconds."""
        self._pause.set() if on else self._pause.clear()

    def retry(self, name: str) -> None:
        """Read the failed files of one tender again, and write a card that failed, without waiting."""
        if name not in self._found:
            return
        record = self._records.get(name)
        if record is None or record.failed:
            self._retry.pop(name, None)
            self._again.add(name)
        if record and record.card == "basic":
            self._card_later.pop(name, None)
            self._card_retry.add(name)

    def status(self) -> dict:
        now, current, work = self._clock(), self._current, self._work
        model = self._model()
        held = self._held() if model else ""
        records, pending = self._records, self.pending
        tenders = []
        for name in sorted(self._found):
            record = records.get(name)
            tender = {"name": name, "ready": bool(record and record.ready), "failed": record.failed if record else [], "state": "done",
                      **self._card_status(record, name, model, held)}
            if name == current and work:
                tender |= {"state": "reading", "file": work.file, "page": work.page, "pages": work.pages,
                           "fraction": work.fraction(), "left": work.left()}
            elif name in pending:
                still = now - self._since.get(name, ("", now))[1] >= SETTLED or name in self._again
                later = now < self._retry.get(name, (0, 0))[0]
                tender["state"] = "later" if later else "queued" if still else "copying"
            elif record is None:
                continue  # an empty folder
            tenders.append(tender)
        return {"root": str(self._root()), "paused": self._pause.is_set(), "tenders": tenders}

    # ---- looking ----------------------------------------------------------

    def look(self) -> None:
        self._looked = now = self._clock()
        root = self._root()
        try:
            tenders, loose = root_content(root)
        except OSError:
            # A folder that cannot be seen is not a folder that was emptied.
            self._tell("root", f"The Tenders folder cannot be opened: {root}")
            return
        self._told.discard("root")
        self._found = {name: files for name, files in tenders.items() if files is not None}
        self._loose(loose, now)
        records = self._follow(root, tenders)
        pending = set()
        for name, files in self._found.items():
            sign = signature(files)
            if self._since.get(name, ("",))[0] != sign:
                self._since[name] = (sign, now)
                self._retry.pop(name, None)  # something changed, so trying again makes sense
            record = records.get(name)
            if name in self._again or (record is None and files) or (record and (record.signature != sign or not record.usable(self._embedder))):
                pending.add(name)
        self._again &= pending
        self._records = records
        self.pending = frozenset(pending)

    def _follow(self, root: Path, tenders: dict) -> dict[str, Record]:
        """Renamed, deleted and returned folders. Gives the tenders that have an index."""
        known: dict[str, Record] = {}
        missing = []
        for record in TenderStore.records():
            folder = Path(record.folder)
            inside = record.folder != "" and folder.parent == root
            if inside and folder.name in tenders:
                known[folder.name] = record
                if record.gone:
                    self._update(record, gone="")
            elif inside or (record.folder and not folder.is_dir()):
                missing.append(record)
        for name, files in self._found.items():
            if name in known or not files or name == self._current:
                continue
            same = [r for r in missing if r.seen == signature(files) and r.name != self._current]
            if len(same) == 1:
                self._adopt(same[0], root / name)
                missing.remove(same[0])
                known[name] = same[0]
        for record in missing:
            if record.name == self._current or Path(record.folder).parent != root:
                continue
            if not record.gone:
                self._update(record, gone=date.today().isoformat())
            elif date.today() - date.fromisoformat(record.gone) > timedelta(days=KEEP_DAYS):
                TenderStore.delete(record.path)
        return known

    def _update(self, record: Record, **values: str) -> None:
        store = TenderStore(record.path)
        try:
            for key, value in values.items():
                store.set_meta(key, value)
                setattr(record, key, value)
        finally:
            store.close()

    def _adopt(self, record: Record, folder: Path) -> None:
        """An index that belongs to a folder with a new name or place."""
        self._make_room(folder.name, record)
        old = record.name
        self._update(record, name=folder.name, folder=str(folder), gone="")
        if old != folder.name:
            self._notify(f"{old} is now called {folder.name}.")

    def _make_room(self, name: str, keep: Record | None = None) -> None:
        """Two tenders never share a name. The one in the Tenders folder keeps it."""
        for record in TenderStore.records():
            if record.name == name and not record.gone and (keep is None or record.path != keep.path):
                self._update(record, gone=date.today().isoformat())

    def _loose(self, names: list[str], now: float) -> None:
        for name in names:
            self._since.setdefault(("loose", name), ("", now))
        for key in [k for k in self._since if isinstance(k, tuple) and k[1] not in names]:
            del self._since[key]
            self._told.discard(f"loose {key[1]}")
        new = [n for n in names if f"loose {n}" not in self._told and now - self._since[("loose", n)][1] >= SETTLED]
        if new:
            self._told.update(f"loose {n}" for n in new)
            more = f" and {len(new) - 5} more" if len(new) > 5 else ""
            self._notify(f"Not in a tender folder, so not read: {', '.join(new[:5])}{more}. "
                         "Put each tender's files in a folder of its own.")

    def _tell(self, key: str, text: str) -> None:
        """Say something once, until it is over."""
        if key not in self._told:
            self._told.add(key)
            self._notify(text)

    # ---- working ----------------------------------------------------------

    def _prepare(self, name: str) -> None:
        folder = self._root() / name
        self._current = name
        self._work = Work(Speeds(), self._clock)
        try:
            if self._indexer is None:
                self._indexer = self._make_indexer()
            first = self._own_index(name, folder)
            retry = name in self._again
            self._again.discard(name)
            changes = self._indexer.update(folder, retry=retry, progress=self._progress, work=self._work)
        except SetupError as error:
            self._tell("setup", str(error))
            self._later(name)
        except Exception as error:
            if not folder.is_dir():
                return  # renamed or removed meanwhile; the next look sorts it out
            log.exception("%s could not be prepared", name)
            self._tell(f"problem {name}", f"{name} could not be prepared. {self._why(name, error)}")
            self._later(name)
        else:
            self._told -= {"setup", f"problem {name}"}
            if changes.busy:
                self._later(name)
            else:
                self._retry.pop(name, None)
            self._report(name, first, changes)
        finally:
            self._current = ""
            self._work = None

    def _why(self, name: str, error: Exception) -> str:
        """What the user can do about it. A damaged index is replaced."""
        if isinstance(error, sqlite3.DatabaseError) and getattr(error, "sqlite_errorcode", 0) & 0xFF in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            for record in TenderStore.records():
                if record.name == name:
                    TenderStore.set_aside(record.path)
            return "Its index was damaged. A new one is made in a minute."
        full = getattr(error, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_FULL
        if full or getattr(error, "errno", 0) == errno.ENOSPC or getattr(error, "winerror", 0) == 112:
            return "The disk is full. Free some space, then it goes on by itself."
        if isinstance(error, MemoryError):
            return "There is not enough free memory. Close some programs, then it goes on by itself."
        return "Tender Reader will try again."

    def _own_index(self, name: str, folder: Path) -> bool:
        """Give the folder its old index when it has one. True for a new tender."""
        records = TenderStore.records()
        for record in records:
            if Path(record.folder) == folder and record.name == name:
                return not record.ready
        # A renamed folder with other changes too, or a tender indexed by hand under this name.
        mine = set()
        for path in self._found.get(name, {}):
            try:
                mine.add(sha256(folder / path))
            except OSError:
                continue
        best, most = None, 0
        for record in records:
            if record.name != name and (record.folder == "" or Path(record.folder).is_dir()):
                continue
            store = TenderStore(record.path)
            theirs = set(store.files().values())
            store.close()
            shared = len(mine & theirs)
            # More than half of both, so that a common form does not join two tenders.
            if shared > most and shared * 2 > len(theirs) and shared * 2 > len(mine):
                best, most = record, shared
        if best:
            self._adopt(best, folder)
            return False
        self._make_room(name)
        return True

    def _later(self, name: str) -> None:
        wait = min(self._retry.get(name, (0, RETRY_FIRST / 2))[1] * 2, RETRY_LAST)
        self._retry[name] = (self._clock() + wait, wait)

    def _progress(self, file: str, done: int, total: int) -> None:
        while self._pause.is_set() and not self._stop.wait(0.3):
            self._look_again()
            if self._work:
                self._work.resumed()
        if self._stop.is_set():
            raise Stopped
        self._look_again()

    def _look_again(self) -> None:
        if self._clock() - self._looked >= EVERY:  # a long scan must not hide a rename elsewhere
            try:
                self.look()
            except Exception:
                log.exception("Could not look at the Tenders folder")

    def _report(self, name: str, first: bool, changes: Changes) -> None:
        failed = [r for r in changes.read if r.status != "ok" and r.file not in changes.busy]
        lines = []
        if first:
            lines.append(f"{name} is ready to search. You can start asking.")
        elif (read := [r for r in changes.read if r.file not in changes.busy]) or changes.removed:
            lines.append(f"{name} is up to date again. Read: {len(read)}. Removed: {len(changes.removed)}.")
        lines += [f"  Problem with {r.file}: {r.reason}" for r in failed]
        if lines:
            self._notify("\n".join(lines))
        if changes.busy:
            self._tell(f"busy {name} {changes.busy}", f"{name}: open in another program, will be tried again: {', '.join(changes.busy)}")
        else:
            self._told = {t for t in self._told if not t.startswith(f"busy {name} ")}
