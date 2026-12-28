"""Messages between a program and the store service: one JSON object per line, UTF-8.

A request is ``{"id", "method", "params"}``, its answer ``{"id", "result"}`` or ``{"id",
"error"}``; an announcement is ``{"event", ...}`` and has no answer.
"""

from __future__ import annotations

import base64
import json
import socket
import threading
from typing import Any

#: Raised only by a change an older program cannot live with, never by an addition
#: (docs/project-store.md, "Versions").
PROTOCOL = 1
#: The longest message taken; a longer one is not a project file.
LIMIT = 1 << 30


def pack(data: bytes | None) -> dict[str, Any]:
    if data is None:
        return {"deleted": True}
    try:
        return {"text": data.decode("utf-8")}
    except UnicodeDecodeError:
        return {"base64": base64.b64encode(data).decode("ascii")}


def unpack(message: dict[str, Any]) -> bytes | None:
    if message.get("deleted"):
        return None
    if isinstance(message.get("text"), str):
        return message["text"].encode("utf-8")
    return base64.b64decode(message["base64"], validate=True)


class Line:
    """One connection. Any thread may send; one thread receives."""

    def __init__(self, sock: socket.socket) -> None:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._socket = sock
        self._reader = sock.makefile("rb")
        self._sending = threading.Lock()

    def send(self, message: dict[str, Any]) -> None:
        data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        with self._sending:
            self._socket.sendall(data + b"\n")

    def receive(self, limit: int = LIMIT) -> dict[str, Any] | None:
        """The next message; None when the other side is gone or does not speak this."""
        try:
            line = self._reader.readline(limit)
            message = json.loads(line) if line.endswith(b"\n") else None
        except (OSError, ValueError):
            return None
        return message if isinstance(message, dict) else None

    def close(self) -> None:
        try:
            self._socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._socket.close()
