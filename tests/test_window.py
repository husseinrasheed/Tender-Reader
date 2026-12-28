import os
import subprocess
import sys
import threading
import time

import pytest
from tender_reader import client
from tender_reader import window as window_module
from tender_reader.progress import Speeds, Work
from tender_reader.service import Control, Service
from tender_reader import system
from tender_reader.window import Link, describe, duration


@pytest.fixture(autouse=True)
def own_data(tmp_path, monkeypatch):
    for module in (window_module, client, sys.modules["tender_reader.progress"], system):
        monkeypatch.setattr(module, "data_dir", lambda: tmp_path)
    return tmp_path


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def tender(**changes):
    return {"name": "HARBOR", "ready": False, "failed": [], "state": "reading", "card": "off", "file": "a.pdf", "page": 3,
            "pages": 40, "fraction": 0.5, "left": 200.0} | changes


# ---- estimates ----


def test_no_number_before_every_kind_of_work_was_measured():
    speeds, clock = Speeds(), Clock()
    work = Work(speeds, clock)
    assert work.left() is None
    work.expect("a.pdf", {"text": 10, "ocr": 2})
    work.planned()
    work.reading("a.pdf", 1, 12)
    work.did("text", 10, 5.0)
    assert work.left() is None  # scanned pages are still unknown
    work.did("ocr", 1, 8.0)
    assert work.left() is None  # so is storing
    work.did("index", 6, 0.6)
    assert work.left() == pytest.approx(8.0 + 0.6)
    clock.now = 3
    assert work.left() == pytest.approx(5.6)
    assert work.fraction() == pytest.approx(11 / 12)


def test_the_next_tender_starts_with_the_saved_speeds(own_data):
    first = Speeds()
    for kind, seconds in (("text", 0.5), ("ocr", 8), ("index", 0.1)):
        first.add(kind, 10, 10 * seconds)
    first.save()
    work = Work(Speeds(), Clock())
    work.expect("b.pdf", {"text": 0, "ocr": 5})
    work.planned()
    assert work.left() == pytest.approx(5 * 8 + 5 * 0.1)
    (own_data / "speeds.json").write_text('{"text": "broken"}')
    assert Speeds().time_for({"text": 1}) is None


def test_old_measurements_fade():
    speeds = Speeds()
    speeds.add("ocr", 50, 50)
    for _ in range(20):
        speeds.add("ocr", 10, 100)
    assert 9 < speeds.time_for({"ocr": 1}) <= 10


def test_a_text_page_that_was_scanned_after_all_is_counted_once():
    work = Work(Speeds(), Clock())
    work.expect("a.pdf", {"text": 4, "ocr": 0})
    work.planned()
    work.reading("a.pdf", 1, 4)
    work.did("ocr", 4, 30)
    assert work.fraction() == 0.99


# ---- words ----


@pytest.mark.parametrize(("seconds", "text"), [
    (5, "less than a minute"), (60, "1 minute"), (200, "3 minutes"), (3590, "1 hour"), (3600, "1 hour"), (5400, "1 hour 30 minutes"), (7300, "2 hours"),
])
def test_duration(seconds, text):
    assert duration(seconds) == text


def test_describe():
    headline, detail, share = describe(tender(), False)
    assert (headline, detail) == ("Preparing", "a.pdf, page 3 of 40\nYou can start in about 3 minutes")
    assert 0 < share < window_module.FIRST_STAGE
    assert describe(tender(left=None), False)[1].endswith("Estimating...")
    assert describe(tender(left=9.0), False)[1].endswith("You can start in less than a minute")
    assert describe(tender(ready=True), False)[1].endswith("New files ready in about 3 minutes")
    assert describe(tender(), True)[1] == "Paused at a.pdf, page 3 of 40"
    both = describe(tender(card="waiting", card_left=300.0), False)[1]
    assert both.endswith("You can start in about 3 minutes. Fully done in about 8 minutes")
    writing = dict(state="done", ready=True, card="writing", card_done=2, card_parts=5, card_left=130.0, card_held="")
    headline, detail, share = describe(tender(**writing), False)
    assert (headline, detail) == ("Ready to search", "Writing the summary card, part 3 of 5\nFully done in about 2 minutes")
    assert window_module.FIRST_STAGE < share < 1
    assert "estimating" in describe(tender(**writing | {"card_left": None}), False)[1]
    assert describe(tender(**writing | {"card_held": "Paused"}), True)[1] == "Summary card: paused"
    basic = tender(state="done", ready=True, card="basic", card_reason="Ollama is not running.")
    assert describe(basic, False) == ("Fully done, basic card", "Ollama is not running.", 1.0)
    done = tender(state="done", ready=True, failed=[["x.pdf", "Locked."]])
    assert describe(done, False) == ("Fully done, basic card", "1 file could not be read", 1.0)


# ---- the real service, with a pretend watcher ----


class FakeWatcher:
    def __init__(self):
        self.asked, self.paused = [], False

    def status(self):
        return {"root": "/tenders", "paused": self.paused, "tenders": [
            tender(), tender(name="محطة ضخ الزرقاء", state="done", ready=True, failed=[["شروط.pdf", "The file is password-protected."]])]}

    def pause(self, on):
        self.paused = on

    def retry(self, name):
        self.asked.append(name)


@pytest.fixture
def service():
    watcher = FakeWatcher()
    control = Control(watcher)
    server = Service(None, control)
    server.announce()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield watcher, control, thread
    server.shutdown()
    server.server_close()


def wait(condition, seconds=10, every=lambda: None):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        every()
        if condition():
            return True
        time.sleep(0.05)
    return False


def test_a_second_start_only_brings_the_first_window_back(service, monkeypatch):
    assert client.ask("show") == {"window": False}
    client.ask("status")
    monkeypatch.setattr(window_module, "Link", None)  # would fail if a second window were made
    assert window_module.main() == 0
    assert client.ask("status")["shows"] == 1


def test_messages_are_given_once(service):
    _, control, _ = service
    control.message("one")
    control.message("two")
    first = client.ask("status", since=0)
    assert first["messages"] == ["one", "two"]
    assert client.ask("status", since=first["last"])["messages"] == []


def test_a_service_that_cannot_start_says_why(own_data, monkeypatch):
    real = subprocess.Popen
    monkeypatch.setattr(window_module.subprocess, "Popen", lambda command, **more: real([sys.executable, "-c", "print('The models are missing.')"], **more))
    link = Link()
    link.start()
    assert link.news.get(timeout=20) == {"problem": "Tender Reader could not start.\nThe models are missing."}
    link.end()


KEPT = []  # Tk crashes when another thread cleans a window up, so none is before the tests end


class FakeTray:
    made = None

    def __init__(self, orders):
        FakeTray.made, self.orders, self.said, self.stopped = self, orders, [], False

    def tell(self, text):
        self.said.append(text)
        return True

    def paused(self, on):
        self.on = on

    def stop(self):
        self.stopped = True


@pytest.fixture
def screen(service):
    tkinter = pytest.importorskip("tkinter")
    link = Link()
    try:
        window = window_module.Window(link, FakeTray)
    except tkinter.TclError:
        pytest.skip("no display")
    KEPT.append(window)
    link.start()
    yield window, FakeTray.made, link
    if not window.closing:
        window.quit()
    link._end.set()


def test_window(service, screen):
    watcher, control, _ = service
    window, tray, _ = screen
    assert wait(lambda: len(window._cards) == 2, every=window.root.update)
    control.message("HARBOR is ready to search. You can start asking.")
    assert wait(lambda: tray.said, every=window.root.update)
    assert tray.said == ["HARBOR is ready to search. You can start asking."]
    window._cards["محطة ضخ الزرقاء"]._retry.invoke()
    assert wait(lambda: watcher.asked == ["محطة ضخ الزرقاء"], every=window.root.update)
    window._pause.invoke()
    assert wait(lambda: watcher.paused and window._pause["text"] == "Continue", every=window.root.update)
    window._hide()
    window.root.update()
    assert window.root.state() == "withdrawn"
    assert wait(lambda: "keeps running" in tray.said[-1], every=window.root.update)
    tray.orders.put("open")
    assert wait(lambda: window.root.state() == "normal", every=window.root.update)
    if os.environ.get("SHOT"):
        window.root.update()
        time.sleep(0.5)
        subprocess.run(["import", "-window", "root", os.environ["SHOT"]], check=True)


def test_the_window_closes_when_the_service_is_told_to_stop(service, screen):
    window, tray, link = screen
    assert wait(lambda: window._cards, every=window.root.update)
    assert client.stop()
    assert wait(lambda: window.closing, every=lambda: window.closing or window.root.update())
    assert tray.stopped
    service[2].join(8)
    assert not service[2].is_alive()


def test_a_service_that_disappears_is_noticed(service, screen):
    window, _, link = screen
    assert wait(lambda: window._cards, every=window.root.update)
    link.news.put({"problem": "Tender Reader stopped unexpectedly."})
    assert wait(lambda: "unexpectedly" in window._notice["text"], every=window.root.update)
    assert window._again.winfo_manager() == "pack"
