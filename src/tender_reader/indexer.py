"""Bring a tender's database in line with its folder. The folder is only read."""

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .files import listing, signature
from .models import Embedder, token_counter
from .progress import Speeds, Work
from .reader import Progress, Reader, sha256
from .records import FileResult
from .store import TenderStore

WINDOWS_PATH_LIMIT = 260


@dataclass
class Changes:
    read: list[FileResult] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    busy: list[str] = field(default_factory=list)  # could not be opened now, worth another try
    unchanged: int = 0


def tender_files(folder: Path) -> list[Path]:
    return [folder / path for path in listing(folder)]


class Indexer:
    def __init__(self, reader: Reader, embedder: Embedder):
        self.reader = reader
        self.embedder = embedder
        self.count = token_counter()

    def update(self, folder: Path, name: str | None = None, retry: bool = False,
               progress: Progress | None = None, done: Callable[[FileResult], None] | None = None,
               work: Work | None = None) -> Changes:
        """Read what is new or changed. `retry` also reads files that failed before.
        `work` is kept up to date for whoever shows the progress.
        Raises FileNotFoundError, and forgets nothing, when the folder itself is gone."""
        files = listing(folder)
        store = self._store(name or folder.name)
        try:
            store.set_meta("folder", str(folder))  # to show pages from the original files
            store.set_meta("seen", signature(files))  # recognises the folder under a new name
            changes = self._update(store, folder, list(files), retry, progress, done, work or Work(Speeds()))
            if not folder.is_dir():
                raise FileNotFoundError(folder)
            store.set_meta("ready", "yes")
            # From before the work: a file changed meanwhile makes the tender due again.
            store.set_meta("signature", "" if changes.busy else signature(files))
            return changes
        finally:
            store.close()

    def _store(self, name: str) -> TenderStore:
        store = TenderStore.open(name)
        if store is None:
            return TenderStore.create(name, self.embedder.name)
        if not store.usable(self.embedder.name):
            # Made by another version of the app: its vectors cannot be compared with ours.
            store.start_over(self.embedder.name)
        return store

    def _update(self, store: TenderStore, folder: Path, paths: list[str], retry: bool, progress, done, work: Work) -> Changes:
        changes = Changes()
        known = store.files()
        failed = store.failed() if retry else set()
        gone = {path: digest for path, digest in known.items() if path not in set(paths)}
        to_read = []
        for path in paths:
            try:
                digest = sha256(folder / path)
            except FileNotFoundError:
                if os.name == "nt" and len(str(folder / path)) >= WINDOWS_PATH_LIMIT:
                    reason = "The path is too long for Windows. Shorten the folder or file name."
                    changes.read.append(result := FileResult(path, "", "failed", reason))
                    store.save(result, self.count, self.embedder)
                continue  # deleted or renamed a moment ago; the next look sees it
            except OSError:
                changes.busy.append(path)
                if path not in known:
                    to_read.append(path)  # to record why it is missing
                continue
            if known.get(path) == digest and path not in failed:
                changes.unchanged += 1
                continue
            old = next((p for p, d in gone.items() if d == digest), None)
            if path not in known and old and Path(old).suffix.lower() == Path(path).suffix.lower():
                store.move(old, path)
                del gone[old]
                changes.moved.append(path)
                continue
            to_read.append(path)
        store.remove(gone)  # before the slow part, so that old text is not found meanwhile
        changes.removed = list(gone)
        plans = {}
        for path in to_read:
            if progress:
                progress(path, 0, 1)
            plans[path] = self.reader.plan(folder / path)
            work.expect(path, plans[path])
        work.planned()
        self.reader.measured = work.did

        def moved_on(path: str, page: int, pages: int) -> None:
            work.reading(path, min(page + 1, pages), pages)
            if progress:
                progress(path, page, pages)

        # Small files first: they are searchable soonest, and they show how fast this computer is.
        for path in sorted(to_read, key=lambda p: sum(plans[p].values())):
            moved_on(path, 0, max(plans[path].get("text", 0) + plans[path].get("ocr", 0), 1))
            result = self.reader.read(folder / path, path, moved_on)
            if result.status == "failed" and not (folder / path).exists():
                work.finished(path)
                continue
            started = time.perf_counter()
            store.save(result, self.count, self.embedder)
            if result.status != "failed":
                office = "office" in plans[path]
                # An office file's text is counted with its reading: it has no pages to count.
                work.did("office" if office else "index", 0 if office else len(result.pages), time.perf_counter() - started)
            work.finished(path)
            changes.read.append(result)
            if done:
                done(result)
        work.speeds.save()
        return changes
