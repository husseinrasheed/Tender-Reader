"""The background service. It answers only this computer, and only with the token."""

import hmac
import json
import logging
import os
import secrets
import signal
import socketserver
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .paths import data_dir
from .tools import ToolProblem, Tools
from .watcher import Watcher

log = logging.getLogger(__name__)
LARGEST_REQUEST = 1_000_000  # bytes


def address_file() -> Path:
    """Where the connector finds the port and the token. New for every start."""
    return data_dir() / "service.json"


class Service(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows it would let another program take over the port

    def __init__(self, tools: Tools):
        self.tools = tools
        self.token = secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", 0), _Handler)  # any free port

    def server_bind(self) -> None:
        # The standard version looks up the computer's name on the network.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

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
            threading.Thread(target=self.server.shutdown).start()  # from this thread it would wait for itself
            return None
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
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_) -> None:
        """Questions about tenders are not written to a log."""


def _ask(tool: str) -> str:
    """Speak to the running service. Empty when there is none."""
    try:
        address = json.loads(address_file().read_text(encoding="utf-8"))
        request = urllib.request.Request(
            f"http://127.0.0.1:{address['port']}/", json.dumps({"tool": tool}).encode(), {"Authorization": f"Bearer {address['token']}"}
        )
        # Company proxies must never see this.
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=3) as reply:
            return json.load(reply)["text"]
    except (OSError, ValueError, KeyError):
        return ""


def running() -> bool:
    return _ask("ping") == "Tender Reader"


def stop() -> bool:
    return bool(_ask("stop"))


def serve(tools: Tools, watcher: Watcher) -> None:
    """Runs until Ctrl+C or a request to stop."""
    service = Service(tools)

    def stop(*_) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    service.announce()
    print("Tender Reader is running. Keep this window open. Ctrl+C stops it.", flush=True)
    watcher.start()
    try:
        service.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        service.withdraw()
        service.server_close()
        watcher.stop()
