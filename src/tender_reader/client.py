"""Speaks to the running service. Light, because the window and the command line use it."""

import json
import urllib.request
from pathlib import Path
from typing import Any

from .paths import data_dir


def address_file() -> Path:
    """Where the port and the token are. New for every start of the service."""
    return data_dir() / "service.json"


def ask(command: str, timeout: float = 3, **arguments: Any) -> dict[str, Any] | None:
    """The service's answer, or None when it is not running."""
    try:
        address = json.loads(address_file().read_text(encoding="utf-8"))
        request = urllib.request.Request(
            f"http://127.0.0.1:{address['port']}/",
            json.dumps({"tool": command, "arguments": arguments}).encode(),
            {"Authorization": f"Bearer {address['token']}"},
        )
        # Company proxies must never see this.
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as reply:
            return json.load(reply)
    except (OSError, ValueError, KeyError):
        return None


def running() -> bool:
    return (ask("ping") or {}).get("text") == "Tender Reader"


def stop() -> bool:
    return ask("stop") is not None
