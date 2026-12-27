"""Bring a tender's database in line with its folder. The folder is only read."""

import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .models import Embedder, token_counter
from .reader import Progress, Reader, sha256
from .records import FileResult
from .store import VERSION, TenderStore


@dataclass
class Changes:
    read: list[FileResult] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    unchanged: int = 0


def ignored(path: Path) -> bool:
    """Temporary and hidden files."""
    if path.name.startswith(("~$", ".")) or path.suffix.lower() in (".tmp", ".crdownload"):
        return True
    attributes = getattr(path.stat(), "st_file_attributes", 0)  # Windows only
    return bool(attributes & stat.FILE_ATTRIBUTE_HIDDEN)


def tender_files(folder: Path) -> list[Path]:
    return sorted(
        p for p in folder.rglob("*")
        if p.is_file() and not ignored(p) and not any(part.startswith(".") for part in p.relative_to(folder).parts)
    )


class Indexer:
    def __init__(self, reader: Reader, embedder: Embedder):
        self.reader = reader
        self.embedder = embedder
        self.count = token_counter()

    def update(self, folder: Path, name: str | None = None, retry: bool = False,
               progress: Progress | None = None, done: Callable[[FileResult], None] | None = None) -> Changes:
        """Read what is new or changed. `retry` also reads files that failed before."""
        store = self._store(name or folder.name)
        try:
            store.set_meta("folder", str(folder))  # to show pages from the original files
            changes = self._update(store, folder, retry, progress, done)
            store.set_meta("ready", "yes")
            return changes
        finally:
            store.close()

    def _store(self, name: str) -> TenderStore:
        store = TenderStore.open(name)
        notes = {}
        if store and (store.meta("version"), store.meta("embedder")) != (VERSION, self.embedder.name):
            # Made by another version of the app: its vectors cannot be compared with ours.
            notes = store.notes()  # Claude's work, not ours to lose
            store.close()
            for leftover in store.path.parent.glob(store.path.name + "*"):
                leftover.unlink()
            store = None
        if store is None:
            store = TenderStore.create(name, self.embedder.name)
            for kind, note in notes.items():
                store.save_note(kind, note)
        return store

    def _update(self, store, folder, retry, progress, done) -> Changes:
        changes = Changes()
        known = store.files()
        failed = store.failed() if retry else set()
        present = {p.relative_to(folder).as_posix(): p for p in tender_files(folder)}
        gone = {path: digest for path, digest in known.items() if path not in present}
        for path, file in present.items():
            try:
                digest = sha256(file)
            except OSError:
                if path in known:
                    continue  # open elsewhere right now: keep what we have
                digest = ""
            if digest and known.get(path) == digest and path not in failed:
                changes.unchanged += 1
                continue
            old = next((p for p, d in gone.items() if digest and d == digest), None)
            if path not in known and old and Path(old).suffix.lower() == file.suffix.lower():
                store.move(old, path)
                del gone[old]
                changes.moved.append(path)
                continue
            result = self.reader.read(file, path, progress)
            store.save(result, self.count, self.embedder)
            changes.read.append(result)
            if done:
                done(result)
        store.remove(gone)
        changes.removed = list(gone)
        return changes
