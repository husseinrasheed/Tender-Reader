"""Speaks to Ollama on this computer, and only there. Optional: everything else works without it."""

import http.client
import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
from collections.abc import Callable
from typing import Any

HOST, PORT = "127.0.0.1", 11434  # never OLLAMA_HOST, which can point to another computer
CONTEXT = 4096
ANSWER = 350  # tokens at most; about 250 are expected


class OllamaProblem(Exception):
    """Ollama cannot write the card. The message is shown to the user."""

    def __init__(self, text: str, again: bool = True):
        super().__init__(text)
        self.again = again  # worth another try later


def refuse_cloud(model: str) -> None:
    if model.lower().endswith("cloud"):
        raise OllamaProblem(f"{model} runs on Ollama's servers. Tender Reader never sends documents out.", again=False)


def check(model: str) -> None:
    """Raises when the model cannot be used here."""
    refuse_cloud(model)
    try:
        listed = _json("GET", "/api/tags", None, 5).get("models") or []
    except (OSError, ValueError, http.client.HTTPException):
        raise OllamaProblem("Ollama is not running.") from None
    names = (model, f"{model}:latest")
    found = next((m for m in listed if m.get("name") in names or m.get("model") in names), None)
    if found is None:
        raise OllamaProblem(f"The model {model} is not installed in Ollama.")
    if found.get("remote_host") or found.get("remote_model"):
        raise OllamaProblem(f"{model} runs on Ollama's servers. Tender Reader never sends documents out.", again=False)


def ask(model: str, system: str, text: str, schema: dict[str, Any], stop: Callable[[], None]) -> str:
    """One answer. `stop` is called often and may raise to give the call up; Ollama then stops working on it."""
    body = {
        "model": model, "stream": True, "think": False, "format": schema, "keep_alive": "5m",
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}],
        # Half of the processor stays free for the user.
        "options": {"temperature": 0, "seed": 1, "num_ctx": CONTEXT, "num_predict": ANSWER, "num_thread": max((os.cpu_count() or 4) // 2, 2)},
    }
    connection = http.client.HTTPConnection(HOST, PORT, timeout=1800)
    news: queue.Queue[Any] = queue.Queue()
    wires: list[socket.socket] = []  # http.client may let go of its socket before the answer has ended
    over = threading.Event()

    def listen() -> None:
        try:
            connection.connect()
            wires.append(connection.sock)
            if over.is_set():
                return connection.close()
            connection.request("POST", "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
            reply = connection.getresponse()
            if reply.status != 200:
                raise OllamaProblem(f"Ollama answered with an error: {_error(reply.read())}")
            for line in reply:
                news.put(json.loads(line))
            news.put(OllamaProblem("Ollama stopped in the middle of an answer."))
        except Exception as error:  # given to the thread that waits
            news.put(error)

    threading.Thread(target=listen, name="ollama", daemon=True).start()
    parts = []
    try:
        while True:
            stop()
            try:
                piece = news.get(timeout=0.1)
            except queue.Empty:
                continue
            if isinstance(piece, OllamaProblem):
                raise piece
            if isinstance(piece, Exception):
                raise OllamaProblem(f"Ollama does not answer ({type(piece).__name__}).") from piece
            if "error" in piece:
                raise OllamaProblem(f"Ollama answered with an error: {str(piece['error'])[:200]}")
            parts.append(piece.get("message", {}).get("content", ""))
            if piece.get("done"):
                return "".join(parts)
    finally:
        over.set()
        for wire in wires:
            try:
                wire.shutdown(socket.SHUT_RDWR)  # ends the listening thread too, which close() does not
            except OSError:
                pass  # already closed


def unload(model: str) -> None:
    """Give the memory back."""
    try:
        _json("POST", "/api/generate", {"model": model, "keep_alive": 0}, 10)
    except (OSError, ValueError, http.client.HTTPException):
        pass  # not running, so nothing is loaded


def _json(method: str, path: str, body: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
    connection = http.client.HTTPConnection(HOST, PORT, timeout=timeout)
    try:
        connection.request(method, path, json.dumps(body).encode() if body else None, {"Content-Type": "application/json"})
        answer = json.loads(connection.getresponse().read())
        if not isinstance(answer, dict):
            raise ValueError("not an object")
        return answer
    finally:
        connection.close()


def _error(data: bytes) -> str:
    try:
        return str(json.loads(data)["error"])[:200]
    except (ValueError, KeyError, TypeError):
        return "no details"


# ---- the laptop -----------------------------------------------------------


def low_battery() -> bool:
    """Running on battery with little left, or with battery saver on."""
    if sys.platform == "darwin":
        try:
            said = subprocess.run(["/usr/bin/pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return False
        left = re.search(r"(\d+)%", said)
        return "'Battery Power'" in said and left is not None and int(left[1]) <= 30
    if os.name != "nt":
        return False
    import ctypes

    class Power(ctypes.Structure):
        _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte), ("saver", ctypes.c_ubyte),
                    ("left", ctypes.c_ulong), ("full", ctypes.c_ulong)]

    power = Power()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power)):
        return False
    return power.ac == 0 and (power.saver == 1 or power.percent <= 30)  # 255 means unknown
