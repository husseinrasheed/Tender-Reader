import os
import shutil
import threading
from datetime import date, timedelta
from pathlib import Path

import pytest
from conftest import FakeEmbedder, words

from tender_reader import paths
from tender_reader.files import listing, root_content
from tender_reader.indexer import Indexer
from tender_reader.reader import SetupError
from tender_reader.records import Block, FileResult, PageRecord
from tender_reader.settings import Settings
from tender_reader.store import Note, TenderStore
from tender_reader.tools import ToolProblem, Tools
from tender_reader.watcher import EVERY, RETRY_FIRST, SETTLED, Stopped, Watcher


class TextReader:
    """Takes every file as plain text, so the tests are about the watcher only."""

    def __init__(self):
        self.seen = []
        self.during = lambda path: None

    def plan(self, path):
        return {"text": 1}

    def read(self, path, name=None, progress=None):
        self.seen.append(name)
        self.during(path)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as error:
            return FileResult(name, "", "failed", f"could not open: {type(error).__name__}")
        from tender_reader.reader import sha256

        if progress:
            progress(name, 1, 1)
        return FileResult(name, sha256(path), "ok", pages=[PageRecord(name, 1, "text")], blocks=[Block("text", 1, text)])


class World:
    def __init__(self, root):
        self.root, self.now, self.said = root, 1000.0, []
        self.reader = TextReader()
        self.embedder = FakeEmbedder()
        self.restart()

    def restart(self):
        self.watcher = Watcher(lambda: Indexer(self.reader, self.embedder), self.embedder.name, self.said.append,
                               lambda: self.root, lambda: self.now)
        self.tools = Tools(self.embedder, pending=lambda: self.watcher.pending)

    def put(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def wait(self, seconds):
        for _ in range(int(seconds / EVERY)):
            self.now += EVERY
            self.watcher.tick()

    def settle(self):
        self.watcher.tick()
        self.wait(SETTLED + EVERY)

    def read(self):
        """The files read since the last question."""
        seen = sorted(self.reader.seen)
        self.reader.seen.clear()
        return seen


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr("tender_reader.indexer.token_counter", lambda: words)
    Settings(reranker=False).save()
    (tmp_path / "Tenders").mkdir()
    return World(tmp_path / "Tenders")


def test_a_tender_waits_until_it_is_still(world):
    world.put("HARBOR/a.txt", "bond one")
    world.watcher.tick()
    world.wait(20)
    world.put("HARBOR/deep/er/b.txt", "bond two")  # still copying
    world.wait(25)
    assert not world.read()
    assert "HARBOR: being prepared" in world.tools.list_tenders()
    with pytest.raises(ToolProblem, match="not prepared yet"):
        world.tools.search_tender("HARBOR", "bond")
    world.wait(10)
    assert world.read() == ["a.txt", "deep/er/b.txt"]
    assert world.said == ["HARBOR is ready to search. You can start asking."]
    assert "HARBOR: ready to search" in world.tools.list_tenders()
    world.wait(300)
    world.restart()
    world.settle()
    assert not world.read() and len(world.said) == 1  # nothing changed, nothing done


def test_growing_file_counts_as_a_change_even_with_the_same_time(world):
    world.put("T/a.txt", "one")
    world.watcher.tick()
    world.wait(25)
    before = (world.root / "T/a.txt").stat()
    world.put("T/a.txt", "one two")
    os.utime(world.root / "T/a.txt", ns=(before.st_atime_ns, before.st_mtime_ns))
    world.wait(25)
    assert not world.read()


def test_addendum_change_and_delete(world):
    for name in "abc":
        world.put(f"T/{name}.txt", f"text {name}")
    world.settle()
    world.read()
    world.put("T/addendum.txt", "deadline extended")
    world.put("T/a.txt", "text a, corrected")
    (world.root / "T/b.txt").unlink()
    world.watcher.tick()
    assert "changes are not included yet" in world.tools.tender_overview("T")
    assert "new changes are being read" in world.tools.list_tenders()
    world.settle()
    assert world.read() == ["a.txt", "addendum.txt"]
    found = world.tools.search_tender("T", "text deadline", 5)
    assert "deadline extended" in found and "corrected" in found and "text b" not in found and "not included" not in found


def test_ignored_and_loose_files(world):
    for name in ("~$bid.docx", "x.tmp", "movie.CRDOWNLOAD", ".hidden", ".git/config", "desktop.ini", "Thumbs.db"):
        world.put(f"T/{name}", "x")
        world.put(name, "x")
    world.put("T/real.txt", "x")
    world.put("bid.pdf", "x")
    (world.root / "Empty").mkdir()
    if os.name != "nt":
        (world.root / "T/link").symlink_to("/etc")
        (world.root / "T/link.txt").symlink_to("/etc/hostname")
    world.settle()
    assert world.read() == ["real.txt"]
    assert [t for t in world.said if "Not in a tender folder" in t] == [
        "Not in a tender folder, so not read: bid.pdf. Put each tender's files in a folder of its own."
    ]
    world.wait(60)
    assert len(world.said) == 2 and "Empty" not in world.tools.list_tenders()


def test_renamed_folder_is_followed_at_once_without_reading(world):
    world.put("Old/a.txt", "bond")
    world.settle()
    world.tools.save_summary("Old", "my summary")
    world.read()
    (world.root / "Old").rename(world.root / "New")
    world.now += EVERY
    world.watcher.tick()
    assert "my summary" in world.tools.tender_overview("New")
    with pytest.raises(ToolProblem, match="Closest|list_tenders"):
        world.tools.tender_overview("Old")
    world.settle()
    assert not world.read() and "Old is now called New." in world.said


def test_renamed_and_changed_folder_reads_only_the_change(world):
    for i in range(4):
        world.put(f"Old/{i}.txt", f"text {i}")
    world.settle()
    world.tools.save_summary("Old", "my summary")
    world.read()
    (world.root / "Old").rename(world.root / "New")
    world.put("New/addendum.txt", "more")
    world.settle()
    assert world.read() == ["addendum.txt"]
    assert "my summary" in world.tools.tender_overview("New")


def test_a_common_form_does_not_join_two_tenders(world):
    world.put("One/form.txt", "company form")
    world.settle()
    world.tools.save_summary("One", "secret of one")
    shutil.move(world.root / "One", world.root.parent / "away")
    world.put("Two/form.txt", "company form")
    world.put("Two/a.txt", "a")
    world.put("Two/b.txt", "b")
    world.settle()
    assert "secret of one" not in world.tools.tender_overview("Two")


def test_a_copied_tender_is_a_new_tender(world):
    world.put("One/a.txt", "a")
    world.settle()
    world.tools.save_summary("One", "secret of one")
    shutil.copytree(world.root / "One", world.root / "Two")  # keeps the modified times
    world.settle()
    assert "secret of one" in world.tools.tender_overview("One")
    assert "secret of one" not in world.tools.tender_overview("Two")


def test_deleted_tender_is_hidden_comes_back_and_is_forgotten_later(world):
    world.put("T/a.txt", "bond")
    world.settle()
    world.tools.save_summary("T", "my summary")
    world.read()
    shutil.move(world.root / "T", world.root.parent / "away")
    world.settle()
    assert "T:" not in world.tools.list_tenders()
    shutil.move(world.root.parent / "away", world.root / "T")
    world.settle()
    assert "my summary" in world.tools.tender_overview("T") and not world.read()

    shutil.rmtree(world.root / "T")
    world.settle()
    record = TenderStore.records()[0]
    store = TenderStore(record.path)
    store.set_meta("gone", (date.today() - timedelta(days=31)).isoformat())
    store.close()
    world.settle()
    assert TenderStore.records() == [] and not list(record.path.parent.iterdir())


def test_a_root_that_cannot_be_seen_changes_nothing(world):
    world.put("T/a.txt", "bond")
    world.settle()
    world.root.rename(world.root.parent / "offline")
    world.settle()
    assert "bond" in world.tools.search_tender("T", "bond")
    assert sum("cannot be opened" in t for t in world.said) == 1


def test_desktop_moved_by_onedrive(world):
    world.put("T/a.txt", "bond")
    world.settle()
    world.read()
    new = world.root.parent / "OneDrive" / "Tenders"
    new.parent.mkdir()
    world.root.rename(new)
    world.root = new
    world.settle()
    assert "bond" in world.tools.search_tender("T", "bond") and not world.read()


def test_a_folder_that_cannot_be_listed_loses_no_files(world, monkeypatch):
    world.put("T/a.txt", "one")
    world.put("T/sub/b.txt", "two")
    world.settle()
    real = os.scandir

    def broken(path):
        if Path(path).name == "sub":
            raise PermissionError(path)
        return real(path)

    monkeypatch.setattr(os, "scandir", broken)
    world.settle()
    assert "two" in world.tools.search_tender("T", "two")


def test_a_locked_file_is_tried_again(world, monkeypatch):
    world.put("T/a.txt", "one")
    world.put("T/open.txt", "two")
    real, locked = Path.open, True

    def open_(self, *args, **kwargs):
        if locked and self.name == "open.txt":
            raise PermissionError(self)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_)
    world.settle()
    assert "ready to search" in world.said[0]
    assert world.said[1:] == ["T: open in another program, will be tried again: open.txt"]
    world.wait(RETRY_FIRST * 4)
    assert len(world.said) == 2  # not repeated at every try
    locked = False
    world.read()
    world.wait(RETRY_FIRST * 8)
    assert world.read() == ["open.txt"] and "two" in world.tools.search_tender("T", "two")


def test_a_change_during_the_work_is_not_missed(world):
    world.put("T/a.txt", "one")
    world.reader.during = lambda path: world.put("T/late.txt", "late words")
    world.settle()
    world.reader.during = lambda path: None
    assert world.watcher.pending == {"T"}
    world.settle()
    assert "late words" in world.tools.search_tender("T", "late")


def test_a_folder_renamed_during_the_work(world):
    for i in range(4):
        world.put(f"Old/{i}.txt", f"text {i}")

    def rename(path):
        if len(world.reader.seen) == 2:
            (world.root / "Old").rename(world.root / "New")

    world.reader.during = rename
    world.settle()
    world.reader.during = lambda path: None
    world.settle()
    assert world.tools.list_tenders() == "- New: ready to search"
    assert "Problem" not in "\n".join(world.said)
    for i in range(4):
        assert f"text {i}" in world.tools.read_section("New", f"{i}.txt", "")


def test_one_bad_tender_does_not_stop_the_others(world):
    world.put("A/a.txt", "x")
    world.put("B/b.txt", "bond")

    def crash(path):
        if path.parent.name == "A":
            raise RuntimeError

    world.reader.during = crash
    world.settle()
    assert "bond" in world.tools.search_tender("B", "bond")
    assert sum("A could not be prepared" in t for t in world.said) == 1
    world.wait(RETRY_FIRST * 10)
    assert len(world.read()) < 8  # waits longer each time
    assert sum("A could not be prepared" in t for t in world.said) == 1


def test_missing_setup_is_said_once_and_recovers(world):
    world.put("A/a.txt", "x")

    def missing(path):
        raise SetupError("Tesseract is not installed.")

    world.reader.during = missing
    world.settle()
    world.wait(RETRY_FIRST * 5)
    assert world.said == ["Tesseract is not installed."]
    world.reader.during = lambda path: None
    world.wait(RETRY_FIRST * 10)
    assert "A: ready to search" in world.tools.list_tenders()


def test_tender_indexed_by_hand_elsewhere_is_left_alone(world, tmp_path):
    (tmp_path / "other/T").mkdir(parents=True)
    (tmp_path / "other/T/a.txt").write_text("by hand")
    Indexer(world.reader, world.embedder).update(tmp_path / "other/T")
    world.settle()
    assert "by hand" in world.tools.search_tender("T", "hand")
    world.put("T/b.txt", "from the folder")  # the same name in Tenders wins
    world.settle()
    assert "by hand" not in world.tools.search_tender("T", "hand folder")


def test_new_app_version_rebuilds_and_keeps_notes(world):
    world.put("T/a.txt", "bond")
    world.settle()
    store = TenderStore.open("T")
    store.save_note("summary", Note("my summary", "today", store.files()))
    store.set_meta("version", "0")
    store.close()
    world.read()
    world.settle()
    assert world.read() == ["a.txt"] and "my summary" in world.tools.tender_overview("T")


def test_stopping_ends_the_work_and_the_next_start_goes_on(world):
    for i in range(3):
        world.put(f"T/{i}.txt", f"text {i}")
    world.reader.during = lambda path: world.watcher._stop.set() if len(world.reader.seen) == 2 else None
    with pytest.raises(Stopped):
        world.settle()
    world.reader.during = lambda path: None
    world.read()
    world.restart()
    world.settle()
    assert world.read() == ["1.txt", "2.txt"]
    assert "ready to search" in world.tools.list_tenders()


def test_the_thread_starts_and_stops(world):
    world.watcher.start()
    world.watcher.stop()
    assert "watcher" not in {t.name for t in threading.enumerate()}


def test_tender_files_are_never_changed(world):
    world.put("T/a.txt", "bond")
    os.chmod(world.root / "T/a.txt", 0o444)
    before = root_content(world.root), (world.root / "T/a.txt").read_bytes()
    world.settle()
    assert (root_content(world.root), (world.root / "T/a.txt").read_bytes()) == before
    assert listing(world.root / "T").keys() == {"a.txt"}


def test_folder_setting(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "desktop", lambda: tmp_path / "OneDrive" / "Desktop")
    assert paths.tenders_dir() == tmp_path / "OneDrive" / "Desktop" / "Tenders"
    Settings(tenders_folder=str(tmp_path / "عطاءات")).save()
    assert paths.tenders_dir() == tmp_path / "عطاءات"


def test_status_tells_each_stage(world):
    def state():
        return {t["name"]: t["state"] for t in world.watcher.status()["tenders"]}

    (world.root / "Empty").mkdir()
    world.put("A/a.txt", "one")
    world.put("B/b.txt", "two")
    world.watcher.tick()
    assert state() == {"A": "copying", "B": "copying"}
    seen = {}
    world.reader.during = lambda path: seen.update({path.name: (state(), world.watcher.status()["tenders"][0])})
    world.settle()
    assert seen["a.txt"][0] == {"A": "reading", "B": "queued"}
    assert (seen["a.txt"][1]["file"], seen["a.txt"][1]["page"], seen["a.txt"][1]["pages"]) == ("a.txt", 1, 1)
    world.settle()
    assert state() == {"A": "done", "B": "done"}
    assert all(t["ready"] for t in world.watcher.status()["tenders"])


def test_pause_holds_new_work_and_search_goes_on(world):
    world.put("A/a.txt", "bond one")
    world.settle()
    world.watcher.pause(True)
    world.put("B/b.txt", "two")
    world.read()
    world.settle()
    assert not world.read()
    assert world.watcher.status()["paused"]
    assert "bond one" in world.tools.search_tender("A", "bond")
    world.watcher.pause(False)
    world.watcher.tick()
    assert world.read() == ["b.txt"]


def test_pause_in_the_middle_of_a_tender(world):
    world.put("A/a.txt", "one")
    world.put("A/b.txt", "two")
    reached = threading.Event()
    world.reader.during = lambda path: (world.watcher.pause(True), reached.set())
    world.watcher.tick()
    world.now += SETTLED
    work = threading.Thread(target=world.watcher.tick)
    work.start()
    assert reached.wait(5)
    work.join(1)
    assert work.is_alive() and len(world.reader.seen) == 1
    world.reader.during = lambda path: None
    world.watcher.pause(False)
    work.join(5)
    assert not work.is_alive() and world.read() == ["a.txt", "b.txt"]


def test_retry_reads_only_the_failed_files_again(world, monkeypatch):
    world.put("A/a.txt", "one")
    world.put("A/locked.txt", "secret")
    real, open_ = world.reader.read, []

    def read(path, name=None, progress=None):
        result = real(path, name, progress)
        return result if open_ or name != "locked.txt" else FileResult(name, result.sha256, "failed", "The file is password-protected.")

    monkeypatch.setattr(world.reader, "read", read)
    world.settle()
    assert world.watcher.status()["tenders"][0]["failed"] == [("locked.txt", "The file is password-protected.")]
    world.read()
    world.wait(300)
    assert not world.read()
    open_.append(True)
    world.watcher.retry("A")
    world.watcher.retry("No such tender")
    world.watcher.tick()
    assert world.read() == ["locked.txt"]
    assert world.watcher.status()["tenders"][0]["failed"] == []
    world.wait(60)
    assert not world.read()
