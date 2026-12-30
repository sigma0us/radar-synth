"""Hands the newest message of each kind to each viewer, so a slow one skips frames."""

import asyncio
import json
from typing import Any


class Viewer:
    """One open page and the messages it has not been sent yet."""

    def __init__(self, waiting: dict[str, str]) -> None:
        """Start with the latest message of each kind."""
        self._waiting = waiting
        self._ready = asyncio.Event()
        if waiting:
            self._ready.set()

    def put(self, kind: str, text: str) -> None:
        """Queue a message, replacing an unsent one of the same kind."""
        self._waiting[kind] = text
        self._ready.set()

    async def take(self) -> list[str]:
        """Wait for messages, then return them all."""
        await self._ready.wait()
        self._ready.clear()
        texts = list(self._waiting.values())
        self._waiting.clear()
        return texts


def encode(kind: str, payload: dict[str, Any]) -> str:
    """Write a message as JSON. Infinities are refused, since browsers cannot read them."""
    return json.dumps({"kind": kind, "data": payload}, allow_nan=False, separators=(",", ":"))


class Hub:
    """Connects the engine's thread to the viewers on the server's event loop."""

    def __init__(self) -> None:
        """Start with no viewers."""
        self._latest: dict[str, str] = {}
        self._viewers: set[Viewer] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def has_viewers(self) -> bool:
        """Whether any page is open."""
        return bool(self._viewers)

    @property
    def viewer_count(self) -> int:
        """How many pages are open."""
        return len(self._viewers)

    def bind(self, loop: asyncio.AbstractEventLoop | None) -> None:
        """Set the event loop the viewers live on, or None once it is closing."""
        self._loop = loop

    def publish(self, kind: str, payload: dict[str, Any]) -> None:
        """Send a message to every viewer. Safe to call from any thread."""
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._deliver, kind, encode(kind, payload))

    def _deliver(self, kind: str, text: str) -> None:
        self._latest[kind] = text
        for viewer in self._viewers:
            viewer.put(kind, text)

    def join(self) -> Viewer:
        """Add a viewer, who first receives the latest message of each kind."""
        viewer = Viewer(dict(self._latest))
        self._viewers.add(viewer)
        return viewer

    def leave(self, viewer: Viewer) -> None:
        """Remove a viewer."""
        self._viewers.discard(viewer)
