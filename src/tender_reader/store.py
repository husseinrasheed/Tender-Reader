"""One SQLite database per tender. Nothing here can see more than one tender."""

import contextlib
import difflib
import json
import os
import sqlite3
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field, fields
from pathlib import Path

import numpy as np

from .chunks import Chunk, make_chunks, sections
from .normalise import match_query, normalise
from .paths import data_dir
from .records import FileResult

VERSION = "3"  # change it when files must be read again: the index is made anew, the notes stay
_SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE files(id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, sha256 TEXT NOT NULL,
                   status TEXT NOT NULL, reason TEXT NOT NULL, paged INTEGER NOT NULL);
CREATE TABLE pages(file_id INTEGER NOT NULL REFERENCES files ON DELETE CASCADE, page INTEGER NOT NULL,
                   method TEXT NOT NULL, confidence REAL, note TEXT NOT NULL, PRIMARY KEY(file_id, page));
CREATE TABLE blocks(file_id INTEGER NOT NULL REFERENCES files ON DELETE CASCADE, seq INTEGER NOT NULL,
                    kind TEXT NOT NULL, page INTEGER NOT NULL, path TEXT NOT NULL, text TEXT NOT NULL,
                    PRIMARY KEY(file_id, seq));
CREATE TABLE chunks(id INTEGER PRIMARY KEY, file_id INTEGER NOT NULL REFERENCES files ON DELETE CASCADE,
                    page INTEGER NOT NULL, kind TEXT NOT NULL, path TEXT NOT NULL, text TEXT NOT NULL,
                    vector BLOB NOT NULL);
CREATE INDEX chunks_file ON chunks(file_id);
CREATE VIRTUAL TABLE words USING fts5(body, tokenize = 'porter unicode61');
CREATE TABLE notes(kind TEXT PRIMARY KEY, text TEXT NOT NULL, saved TEXT NOT NULL, files TEXT NOT NULL);
CREATE TABLE card(topic TEXT PRIMARY KEY, mark TEXT NOT NULL, items TEXT NOT NULL);
CREATE TRIGGER chunks_gone AFTER DELETE ON chunks BEGIN DELETE FROM words WHERE rowid = old.id; END;
"""


@dataclass
class Hit:
    id: int
    tender: str
    file: str
    page: int
    paged: bool
    method: str
    confidence: float | None
    kind: str
    path: list[str]
    text: str
    score: float = 0.0

    @property
    def scanned(self) -> bool:
        return self.method == "ocr"

    def for_models(self) -> str:
        return indexed_text(self.file, self.path, self.page, self.text)


@dataclass
class Record:
    """A tender's index as the watcher sees it."""

    path: Path
    name: str
    folder: str
    seen: str  # signature of the folder when work on it last began
    signature: str  # the same, once everything was in the index
    ready: str
    gone: str  # the day its folder disappeared
    version: str
    embedder: str
    card: str  # empty, done or basic
    card_for: str  # what the card was made from
    card_reason: str  # why it is only the basic one
    card_again: str  # yes when another try could help
    failed: list[tuple[str, str]] = field(default_factory=list)  # file and reason

    def usable(self, embedder: str) -> bool:
        return (self.version, self.embedder) == (VERSION, embedder)


@dataclass
class FileInfo:
    path: str
    status: str
    reason: str
    paged: bool
    pages: int
    scanned: int


@dataclass
class StoredBlock:
    file: str
    kind: str
    page: int
    paged: bool
    scanned: bool
    path: list[str]
    text: str

    @property
    def place(self) -> str:
        return place(self.page, self.paged)


@dataclass
class Note:
    """Something Claude wrote about the tender."""

    text: str
    saved: str
    files: dict[str, str]  # path and SHA-256 of the files at that time


def place(page: int, paged: bool) -> str:
    return f"page {page}" if paged else "no page numbers"


def indexed_text(file: str, path: list[str], page: int, text: str) -> str:
    """What both searches see. The tender's name is left out: it is the same for every
    chunk in this database, and a renamed folder then needs no new vectors."""
    return " > ".join([file, *path, f"page {page}"]) + "\n" + text


def closest(name: str, names: Iterable[str]) -> list[str]:
    """The names most like a mistyped one."""
    plain = {normalise(n): n for n in names}
    wanted = normalise(name)
    inside = [n for key, n in plain.items() if wanted and (wanted in key or key in wanted)]
    alike = [plain[key] for key in difflib.get_close_matches(wanted, plain, n=3, cutoff=0.4)]
    return list(dict.fromkeys(inside + alike))[:3]


def index_dir() -> Path:
    return data_dir() / "index"


class TenderStore:
    def __init__(self, path: Path):
        self.path = path
        self.db = sqlite3.connect(path, timeout=10)
        self.db.execute("PRAGMA foreign_keys = ON")
        self._vectors: tuple[int, np.ndarray, np.ndarray] | None = None

    # ---- opening ----------------------------------------------------------

    @classmethod
    def create(cls, name: str, embedder: str) -> "TenderStore":
        index_dir().mkdir(parents=True, exist_ok=True)
        # The file name says nothing about the tender, so renaming a folder is one update.
        store = cls(index_dir() / f"{uuid.uuid4().hex}.db")
        store.db.execute("PRAGMA journal_mode = WAL")
        store.db.executescript(_SCHEMA)
        with store.db:
            store.db.executemany(
                "INSERT INTO meta VALUES (?, ?)", [("version", VERSION), ("name", name), ("embedder", embedder)]
            )
        return store

    @classmethod
    def records(cls) -> list[Record]:
        """Every index, those of deleted tenders included."""
        found = []
        for path in sorted(index_dir().glob("*.db")):
            store = cls(path)
            try:
                meta = dict(store.db.execute("SELECT key, value FROM meta"))
                if "name" in meta:
                    known = {f.name: meta.get(f.name, "") for f in fields(Record) if f.name not in ("path", "failed")}
                    failed = store.db.execute("SELECT path, reason FROM files WHERE status != 'ok' ORDER BY path").fetchall()
                    found.append(Record(path, **known, failed=failed))
            except sqlite3.DatabaseError:
                continue  # half-created or damaged; indexing again makes a new one
            finally:
                store.close()
        return found

    @classmethod
    def all(cls) -> dict[str, Path]:
        """Tender names and their databases, without tenders whose folder was deleted."""
        return {r.name: r.path for r in cls.records() if not r.gone}

    @staticmethod
    def set_aside(path: Path) -> None:
        """A damaged index. The tender gets a new one, and this one stays for a look at what Claude had saved."""
        with contextlib.suppress(OSError):
            os.replace(path, path.with_suffix(".damaged"))
        for ending in ("-wal", "-shm"):
            with contextlib.suppress(OSError):
                path.with_name(path.name + ending).unlink(missing_ok=True)

    @staticmethod
    def delete(path: Path) -> None:
        for file in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
            file.unlink(missing_ok=True)

    @classmethod
    def open(cls, name: str) -> "TenderStore | None":
        path = cls.all().get(name)
        return cls(path) if path else None

    def close(self) -> None:
        self.db.close()

    def meta(self, key: str) -> str:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else ""

    def usable(self, embedder: str) -> bool:
        return (self.meta("version"), self.meta("embedder")) == (VERSION, embedder)

    def start_over(self, embedder: str) -> None:
        """Empty the index, but keep the tender's name and what Claude wrote. All or nothing,
        and in the same file, because Windows does not delete a file that is being searched."""
        name, notes = self.meta("name"), self.notes()
        self.db.execute("PRAGMA foreign_keys = OFF")
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                for table in ("words", "chunks", "blocks", "pages", "files", "notes", "card", "meta"):
                    self.db.execute(f"DROP TABLE IF EXISTS {table}")
                statement = ""
                for line in _SCHEMA.splitlines():
                    statement += line + "\n"
                    if sqlite3.complete_statement(statement):
                        self.db.execute(statement)
                        statement = ""
                self.db.executemany("INSERT INTO meta VALUES (?, ?)", [("version", VERSION), ("name", name), ("embedder", embedder)])
                self.db.executemany(
                    "INSERT INTO notes VALUES (?, ?, ?, ?)",
                    [(k, n.text, n.saved, json.dumps(n.files, ensure_ascii=False)) for k, n in notes.items()],
                )
        finally:
            self.db.execute("PRAGMA foreign_keys = ON")

    def set_meta(self, key: str, value: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))

    def rename(self, name: str) -> None:
        self.set_meta("name", name)

    # ---- writing ----------------------------------------------------------

    def files(self) -> dict[str, str]:
        """Path and SHA-256 of every file already handled, failed ones included."""
        return dict(self.db.execute("SELECT path, sha256 FROM files"))

    def failed(self) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT path FROM files WHERE status != 'ok'")}

    def move(self, old: str, new: str) -> None:
        """A file that only changed its name. Its name is part of the keyword index."""
        with self.db:
            self.db.execute("UPDATE files SET path = ? WHERE path = ?", (new, old))
            rows = self.db.execute(
                "SELECT c.id, c.path, c.page, c.text FROM chunks c JOIN files f ON f.id = c.file_id WHERE f.path = ?", (new,)
            ).fetchall()
            for id_, path, page, text in rows:
                body = normalise(indexed_text(new, json.loads(path), page, text))
                self.db.execute("UPDATE words SET body = ? WHERE rowid = ?", (body, id_))

    def remove(self, paths: Iterable[str]) -> None:
        with self.db:
            self.db.executemany("DELETE FROM files WHERE path = ?", [(p,) for p in paths])

    def save(self, result: FileResult, count, embedder) -> list[Chunk]:
        """Replace everything known about one file. A crash leaves the old version whole."""
        chunks = make_chunks(result, count)
        bodies = [indexed_text(result.file, c.path, c.page, c.text) for c in chunks]
        vectors = embedder.passages(bodies) if bodies else []
        with self.db:
            self.db.execute("DELETE FROM files WHERE path = ?", (result.file,))
            file_id = self.db.execute(
                "INSERT INTO files(path, sha256, status, reason, paged) VALUES (?, ?, ?, ?, ?)",
                (result.file, result.sha256, result.status, result.reason, result.paged),
            ).lastrowid
            self.db.executemany(
                "INSERT INTO pages VALUES (?, ?, ?, ?, ?)",
                [(file_id, p.page, p.method, p.confidence, p.note) for p in result.pages],
            )
            self.db.executemany(
                "INSERT INTO blocks VALUES (?, ?, ?, ?, ?, ?)",
                [(file_id, i, b.kind, b.page, _dump(path), b.text) for i, (b, path) in enumerate(sections(result))],
            )
            for chunk, body, vector in zip(chunks, bodies, vectors, strict=True):
                id_ = self.db.execute(
                    "INSERT INTO chunks(file_id, page, kind, path, text, vector) VALUES (?, ?, ?, ?, ?, ?)",
                    (file_id, chunk.page, chunk.kind, _dump(chunk.path), chunk.text, vector.tobytes()),
                ).lastrowid
                self.db.execute("INSERT INTO words(rowid, body) VALUES (?, ?)", (id_, normalise(body)))
        return chunks

    # ---- notes written by Claude ------------------------------------------

    def notes(self) -> dict[str, Note]:
        try:
            rows = self.db.execute("SELECT kind, text, saved, files FROM notes").fetchall()
        except sqlite3.OperationalError:
            return {}  # an index from before notes existed
        return {kind: Note(text, saved, json.loads(files)) for kind, text, saved, files in rows}

    def save_note(self, kind: str, note: Note) -> None:
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO notes VALUES (?, ?, ?, ?)",
                (kind, note.text, note.saved, json.dumps(note.files, ensure_ascii=False)),
            )

    # ---- the local model's card -------------------------------------------

    def card_parts(self) -> dict[str, tuple[str, str]]:
        """Topic: what it was made from, and its items as JSON."""
        try:
            return {t: (mark, items) for t, mark, items in self.db.execute("SELECT topic, mark, items FROM card")}
        except sqlite3.OperationalError:
            return {}  # an index from before cards existed

    def save_card_part(self, topic: str, mark: str, items: str) -> None:
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS card(topic TEXT PRIMARY KEY, mark TEXT NOT NULL, items TEXT NOT NULL)")
            self.db.execute("INSERT OR REPLACE INTO card VALUES (?, ?, ?)", (topic, mark, items))

    # ---- reading ----------------------------------------------------------

    def overview(self) -> list[FileInfo]:
        rows = self.db.execute(
            """SELECT f.path, f.status, f.reason, f.paged, count(p.page), coalesce(sum(p.method = 'ocr'), 0)
               FROM files f LEFT JOIN pages p ON p.file_id = f.id GROUP BY f.id ORDER BY f.path"""
        )
        return [FileInfo(r[0], r[1], r[2], bool(r[3]), r[4], r[5]) for r in rows]

    def blocks(self, file: str | None = None) -> list[StoredBlock]:
        """Everything read, in order, from one file or from the whole tender."""
        rows = self.db.execute(
            """SELECT f.path, b.kind, b.page, f.paged, p.method, b.path, b.text
               FROM blocks b JOIN files f ON f.id = b.file_id
               LEFT JOIN pages p ON p.file_id = b.file_id AND p.page = b.page
               WHERE ?1 IS NULL OR f.path = ?1 ORDER BY f.path, b.seq""",
            (file,),
        )
        return [StoredBlock(r[0], r[1], r[2], bool(r[3]), r[4] == "ocr", json.loads(r[5]), r[6]) for r in rows]

    # ---- searching --------------------------------------------------------

    def by_words(self, question: str, limit: int) -> list[int]:
        query = match_query(question)
        if not query:
            return []
        rows = self.db.execute("SELECT rowid FROM words WHERE words MATCH ? ORDER BY rank LIMIT ?", (query, limit))
        return [r[0] for r in rows]

    def by_meaning(self, vector: np.ndarray, limit: int) -> list[int]:
        # Changes when any other connection has written, so the cache is never stale.
        version = self.db.execute("PRAGMA data_version").fetchone()[0] + self.db.total_changes
        if self._vectors is None or self._vectors[0] != version:
            rows = self.db.execute("SELECT id, vector FROM chunks ORDER BY id").fetchall()
            ids = np.array([r[0] for r in rows], dtype=np.int64)
            matrix = np.frombuffer(b"".join(r[1] for r in rows), dtype=np.float32).reshape(len(rows), -1)
            self._vectors = (version, ids, matrix)
        _, ids, matrix = self._vectors
        if not len(ids):
            return []
        return ids[np.argsort(-(matrix @ vector), kind="stable")[:limit]].tolist()

    def hits(self, ids: list[int]) -> list[Hit]:
        marks = ",".join("?" * len(ids))
        tender = self.meta("name")
        rows = self.db.execute(
            f"""SELECT c.id, f.path, c.page, f.paged, p.method, p.confidence, c.kind, c.path, c.text
                FROM chunks c JOIN files f ON f.id = c.file_id
                LEFT JOIN pages p ON p.file_id = c.file_id AND p.page = c.page WHERE c.id IN ({marks})""",
            ids,
        )
        found = {
            r[0]: Hit(r[0], tender, r[1], r[2], bool(r[3]), r[4] or "text", r[5], r[6], json.loads(r[7]), r[8]) for r in rows
        }
        return [found[i] for i in ids if i in found]


def _dump(path: list[str]) -> str:
    return json.dumps(path, ensure_ascii=False)
