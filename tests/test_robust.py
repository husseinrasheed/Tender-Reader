"""Damage, crashes and full disks: what must not stop the app for good."""

import errno
import logging
import os
import sqlite3
import subprocess
import sys
import time

import pytest
from test_watcher import World, words

from tender_reader import client, system
from tender_reader import window as window_module
from tender_reader.indexer import DEADLY
from tender_reader.settings import Settings
from tender_reader.store import TenderStore
from tender_reader.system import Lock
from tender_reader.watcher import RETRY_FIRST


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr("tender_reader.indexer.token_counter", lambda: words)
    Settings(reranker=False).save()
    (tmp_path / "Tenders").mkdir()
    return World(tmp_path / "Tenders")


@pytest.mark.parametrize("damage", ["", "{", "[]", "null", '{"tenders_folder": 5, "card_model": null}'])
def test_damaged_settings_fall_back(tmp_path, damage):
    (tmp_path / "settings.json").write_text(damage)
    assert Settings.load() == Settings()


class Crash(BaseException):
    """Ends the program at once, so that nothing after it is run."""


def crash_on(world, monkeypatch, name):
    """Reading this file behaves like a crash of the whole process: no cleaning up."""
    real, crashes = world.reader.read, []

    def read(path, file=None, progress=None):
        if file == name:
            crashes.append(file)
            monkeypatch.setattr(TenderStore, "set_meta", lambda *_: None)
            raise Crash
        return real(path, file, progress)

    monkeypatch.setattr(world.reader, "read", read)
    return crashes


def test_a_file_that_crashes_the_reader_is_given_up(world, monkeypatch):
    set_meta = TenderStore.set_meta
    world.put("HARBOR/bad.pdf", "boom")
    world.put("HARBOR/good.txt", "The bid bond is 2%")
    crashes = crash_on(world, monkeypatch, "bad.pdf")
    for _ in range(2):
        with pytest.raises(Crash):
            world.settle()
        monkeypatch.setattr(TenderStore, "set_meta", set_meta)
        world.restart()
    world.settle()
    assert len(crashes) == 2
    assert world.watcher.status()["tenders"][0]["failed"] == [("bad.pdf", DEADLY)]
    assert "bid bond" in world.tools.search_tender("HARBOR", "bond")
    world.wait(300)
    assert len(crashes) == 2
    world.watcher.retry("HARBOR")  # the user may insist
    with pytest.raises(Crash):
        world.watcher.tick()
    assert len(crashes) == 3


def test_one_crash_can_be_a_power_cut(world, monkeypatch):
    set_meta, read = TenderStore.set_meta, world.reader.read
    world.put("HARBOR/a.txt", "The bid bond is 2%")
    crash_on(world, monkeypatch, "a.txt")
    with pytest.raises(Crash):
        world.settle()
    monkeypatch.setattr(TenderStore, "set_meta", set_meta)
    monkeypatch.setattr(world.reader, "read", read)
    world.restart()
    world.settle()
    assert world.watcher.status()["tenders"][0]["failed"] == []


def test_a_damaged_index_is_made_again(world, tmp_path):
    world.put("HARBOR/a.txt", "The bid bond is 2% " * 400)
    world.settle()
    [index] = (tmp_path / "index").glob("*.db")
    db = sqlite3.connect(index)
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    data = bytearray(index.read_bytes())
    for page in range(3 * 4096, len(data), 4096):
        data[page : page + 200] = b"\xff" * 200
    index.write_bytes(data)
    world.put("HARBOR/b.txt", "An addendum")
    world.settle()
    world.wait(RETRY_FIRST * 4)
    assert "bid bond" in world.tools.search_tender("HARBOR", "bond")
    assert "addendum" in world.tools.search_tender("HARBOR", "addendum")


@pytest.mark.parametrize(("error", "words_"), [
    (OSError(errno.ENOSPC, "No space left"), "The disk is full"), (MemoryError(), "not enough free memory"), (RuntimeError("?"), "will try again"),
])
def test_the_reason_is_one_the_user_can_act_on(world, monkeypatch, error, words_):
    world.put("HARBOR/a.txt", "text")
    real = TenderStore.save

    def save(*_):
        raise error

    monkeypatch.setattr(TenderStore, "save", save)
    world.settle()
    assert words_ in world.said[0]
    monkeypatch.setattr(TenderStore, "save", real)
    world.wait(RETRY_FIRST + 10)
    assert world.said[1:] == ["HARBOR is ready to search. You can start asking."]


def test_a_lock_is_held_once_and_freed_by_a_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(system, "data_dir", lambda: tmp_path)
    code = ("import os, sys, time\nos.environ['TENDER_READER_DATA'] = sys.argv[1]\nfrom tender_reader.system import Lock\n"
            "lock = Lock('service')\nprint(lock.take(), flush=True)\ntime.sleep(60)")
    other = subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], stdout=subprocess.PIPE, text=True)
    assert other.stdout.readline() == "True\n"
    mine = Lock("service")
    assert not mine.take()
    other.kill()
    other.wait()
    assert mine.take(wait=5)
    mine.close()


def test_logs_are_kept_small_and_hold_the_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(system, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(system, "LOG_BYTES", 2000)
    root = logging.getLogger()
    before, level = root.handlers, root.level
    try:
        system.log_to_file("service.log")
        for n in range(200):
            logging.getLogger("tender_reader.x").info("محطة %d", n)
        assert "محطة 199" in (tmp_path / "logs/service.log").read_text(encoding="utf-8")
        assert len(list((tmp_path / "logs").iterdir())) == 3
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers = before
        root.setLevel(level)


def test_a_crashed_service_is_started_again_but_not_for_ever(tmp_path, monkeypatch):
    """The pretend service answers one question, then dies."""
    for module in (window_module, system, client):
        monkeypatch.setattr(module, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(window_module, "EVERY", 0.05)
    code = f"""
import json, os, http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        data = json.dumps(dict(tenders=[], last=0, messages=[], stopping=False, shows=0, paused=False, root="/")).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data); self.wfile.flush()
        os._exit(3)
s = http.server.HTTPServer(("127.0.0.1", 0), H)
open({str(tmp_path / "service.json")!r}, "w").write(json.dumps(dict(port=s.server_port, token="x")))
s.serve_forever()
"""
    real, started = subprocess.Popen, []

    def start(command, **more):
        started.append(command)
        return real([sys.executable, "-c", code], **more)

    monkeypatch.setattr(window_module.subprocess, "Popen", start)
    link = window_module.Link()
    link.start()
    end, problem = time.monotonic() + 30, None
    while problem is None and time.monotonic() < end:
        problem = link.news.get(timeout=30).get("problem")
    link.end()
    assert problem == "Tender Reader stopped unexpectedly."
    assert len(started) == window_module.CRASHES
    assert (tmp_path / "logs/last-crash.txt").exists()


def test_start_with_windows_is_only_offered_there():
    if os.name != "nt":
        assert not system.can_start_with_windows() and not system.starts_with_windows()


def test_start_with_windows(monkeypatch, tmp_path):
    """Against a pretend registry: on, switched off in Windows Settings, on again, off."""
    values = {}

    class Key:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self.path

        def __exit__(self, *_):
            pass

    class Registry:
        HKEY_CURRENT_USER, REG_SZ, KEY_SET_VALUE = "HKCU", 1, 2
        OpenKey = CreateKey = staticmethod(lambda _, path, *__: Key(path))

        @staticmethod
        def QueryValueEx(key, name):
            if (key, name) not in values:
                raise FileNotFoundError
            return values[key, name], 1

        @staticmethod
        def SetValueEx(key, name, _, __, value):
            values[key, name] = value

        @staticmethod
        def DeleteValue(key, name):
            if (key, name) not in values:
                raise FileNotFoundError
            del values[key, name]

    monkeypatch.setitem(sys.modules, "winreg", Registry)
    monkeypatch.setattr(system.sys, "executable", str(tmp_path / "python.exe"))
    program = tmp_path / "tender-reader-window.exe"
    program.touch()
    path = os.name
    monkeypatch.setattr(system, "_window_program", lambda: program)
    monkeypatch.setattr(system.os, "name", "nt")
    try:
        assert not system.starts_with_windows()
        system.start_with_windows(True)
        assert system.starts_with_windows()
        assert values[system._RUN, "TenderReader"] == f'"{program}" --hidden'
        values[system._SWITCHED_OFF, "TenderReader"] = bytes([3] + [0] * 11)
        assert not system.starts_with_windows()
        system.start_with_windows(True)
        assert system.starts_with_windows()
        system.start_with_windows(False)
        system.start_with_windows(False)
        assert not system.starts_with_windows()
    finally:
        monkeypatch.setattr(system.os, "name", path)


@pytest.mark.parametrize(("said", "low"), [
    ("Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t23%; discharging; 2:10 remaining", True),
    ("Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t80%; discharging; 9:10 remaining", False),
    ("Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t12%; charging", False),
    ("Now drawing from 'AC Power'\n", False),
])
def test_low_battery_on_a_mac(monkeypatch, said, low):
    from tender_reader import ollama

    monkeypatch.setattr(ollama.sys, "platform", "darwin")
    monkeypatch.setattr(ollama.subprocess, "run", lambda *_, **__: subprocess.CompletedProcess([], 0, said))
    assert ollama.low_battery() is low


def test_a_mac_notice_never_runs_a_tender_name(monkeypatch):
    asked = []
    monkeypatch.setattr(window_module.subprocess, "run", lambda command, **_: asked.append(command))
    name = '" & (do shell script "x") & " is ready'
    assert window_module.MacNotices(None).tell(name)
    end = time.monotonic() + 5
    while not asked and time.monotonic() < end:
        time.sleep(0.01)
    assert asked[0][-1] == name
    assert not any(name in part for part in asked[0][:-1])
