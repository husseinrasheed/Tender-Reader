"""The background service. It answers only this computer, and only with the token."""

import hmac
import json
import logging
import os
import secrets
import signal
import socketserver
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .client import address_file
from .tools import ToolProblem, Tools
from .watcher import Watcher

log = logging.getLogger(__name__)
LARGEST_REQUEST = 1_000_000  # bytes
WINDOW_ALIVE = 6  # seconds; an open window asks at least every 2


class Control:
    """What the window asks for. Not offered to Claude."""

    names = ("status", "pause", "retry", "show")

    def __init__(self, watcher: Watcher):
        self._watcher = watcher
        self._messages: deque[tuple[int, str]] = deque(maxlen=50)
        self._last = 0
        self._shows = 0
        self._window_seen = float("-inf")
        self._stopping = threading.Event()
        self._told = threading.Event()

    def message(self, text: str) -> None:
        self._last += 1
        self._messages.append((self._last, text))

    def status(self, since: int = 0) -> dict:
        self._window_seen = time.monotonic()
        if self._stopping.is_set():
            self._told.set()
        return {
            **self._watcher.status(), "stopping": self._stopping.is_set(), "shows": self._shows, "last": self._last,
            "messages": [text for number, text in list(self._messages) if number > since],
        }

    def pause(self, on: bool) -> dict:
        self._watcher.pause(bool(on))
        return {}

    def retry(self, tender: str) -> dict:
        self._watcher.retry(tender)
        return {}

    def show(self) -> dict:
        """A second start of the window brings the first one to the front."""
        open_ = time.monotonic() - self._window_seen < WINDOW_ALIVE
        self._shows += open_
        return {"window": open_}

    def goodbye(self) -> None:
        """Give an open window the time to see that it should close too."""
        self._stopping.set()
        if time.monotonic() - self._window_seen < WINDOW_ALIVE:
            self._told.wait(WINDOW_ALIVE)


class Service(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows it would let another program take over the port

    def __init__(self, tools: Tools, control: "Control | None" = None):
        self.tools = tools
        self.control = control
        self.token = secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", 0), _Handler)  # any free port

    def server_bind(self) -> None:
        # The standard version looks up the computer's name on the network.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def end(self) -> None:
        if self.control:
            self.control.goodbye()
        self.shutdown()

    def announce(self) -> None:
        path = address_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        fresh = path.with_name(f"service.{os.getpid()}.tmp")
        with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump({"port": self.server_port, "token": self.token}, f)
        os.replace(fresh, path)

    def withdraw(self) -> None:
        try:
            if json.loads(address_file().read_text(encoding="utf-8"))["token"] == self.token:
                address_file().unlink()
        except (OSError, ValueError, KeyError):
            pass


class _Handler(BaseHTTPRequestHandler):
    server: Service
    timeout = 30

    def do_POST(self) -> None:
        given = self.headers.get("Authorization", "")
        if not hmac.compare_digest(given.encode(), f"Bearer {self.server.token}".encode()):
            return self._reply(401, {"error": "Wrong token."})
        try:
            size = int(self.headers.get("Content-Length", ""))
            if not 0 <= size <= LARGEST_REQUEST:
                for _ in range(min(max(size, 0), 50 * LARGEST_REQUEST) // 65536 + 1):
                    if not self.rfile.read(min(size, 65536)):  # hanging up unread looks like a crash to the caller
                        break
                    size -= 65536
                    if size <= 0:
                        break
                raise ValueError
            request = json.loads(self.rfile.read(size))
            tool, arguments = request["tool"], request.get("arguments", {})
            if not isinstance(arguments, dict):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return self._reply(400, {"error": "The request is not valid or too large."})
        if tool == "ping":
            return self._reply(200, {"text": "Tender Reader"})
        if tool == "stop":
            self._reply(200, {"text": "Stopping"})
            threading.Thread(target=self.server.end).start()  # from this thread it would wait for itself
            return None
        if self.server.control and tool in Control.names:
            try:
                return self._reply(200, getattr(self.server.control, tool)(**arguments))
            except Exception:
                log.exception("%s failed", tool)
                return self._reply(500, {"error": "Tender Reader had an unexpected problem."})
        if tool not in Tools.names:
            return self._reply(404, {"error": "Unknown tool."})
        try:
            answer = getattr(self.server.tools, tool)(**arguments)
        except ToolProblem as problem:
            return self._reply(200, {"error": str(problem)})
        except Exception as error:
            log.exception("%s failed", tool)
            return self._reply(500, {"error": f"Tender Reader had an unexpected problem ({type(error).__name__})."})
        self._reply(200, {"text": answer} if isinstance(answer, str) else answer)

    def _reply(self, status: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except ConnectionError:
            pass  # whoever asked did not wait for the answer

    def log_message(self, *_) -> None:
        """Questions about tenders are not written to a log."""


def serve(tools: Tools, watcher: Watcher, control: Control) -> None:
    """Runs until Ctrl+C or a request to stop."""
    service = Service(tools, control)

    def stop(*_) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    service.announce()
    print("Tender Reader is running. Ctrl+C stops it.", flush=True)
    watcher.start()
    try:
        service.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        service.withdraw()
        service.server_close()
        watcher.stop()


def step_back() -> None:
    """Let every other program go first. Tesseract, started from here, inherits it."""
    if os.name != "nt":
        os.nice(10)
        return
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    if not kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x4000):  # BELOW_NORMAL_PRIORITY_CLASS
        log.warning("Low priority was refused (error %d)", ctypes.get_last_error())
