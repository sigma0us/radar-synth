"""The web server: the page, the live connection, and who may do what."""

import asyncio
import ipaddress
import socket
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager, suppress
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

import anyio
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import HTTPConnection, Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocket, WebSocketDisconnect

from radar_synth.view.engine import Engine
from radar_synth.view.hub import Hub, encode
from radar_synth.view.schema import RBWS_HZ, SPANS_HZ, parse_command

STATIC = Path(__file__).parent / "static"
MAX_VIEWERS = 20
VIEW_ONLY = "View only. Change settings on the computer running the server."
POLICY_VIOLATION = 1008
TRY_AGAIN_LATER = 1013
HEADERS = {
    "content-security-policy": "default-src 'self'; connect-src 'self' ws:; frame-ancestors 'none'",
    "x-content-type-options": "nosniff",
    "cache-control": "no-cache",
}


def _is_address(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def is_known_host(header: str) -> bool:
    """Whether a Host header names this computer.

    Another web site can point its own name at this computer and so reach the server through
    the user's browser. It cannot do that with a bare address or with this computer's name.
    """
    host = (urlsplit(f"//{header}").hostname or "").lower()
    own = socket.gethostname().lower().removesuffix(".local")
    return _is_address(host) or host in {"localhost", own, f"{own}.local"}


def may_control(connection: HTTPConnection) -> bool:
    """Whether a connection comes from this computer. Others may only watch."""
    host = connection.client.host if connection.client else ""
    return _is_address(host) and ipaddress.ip_address(host).is_loopback


class HostGuard:
    """Refuses requests that do not name this computer."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap an application."""
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass on a request, or refuse it."""
        if scope["type"] == "lifespan" or is_known_host(
            HTTPConnection(scope).headers.get("host", "")
        ):
            await self._app(scope, receive, send)
        elif scope["type"] == "websocket":
            await WebSocket(scope, receive, send).close(POLICY_VIOLATION)
        else:
            response = PlainTextResponse("Unknown host name", status_code=400)
            await response(scope, receive, send)


def _same_site(connection: HTTPConnection) -> bool:
    origin = connection.headers.get("origin")
    return origin is None or urlsplit(origin).netloc == connection.headers.get("host")


def _explain(exc: ValueError) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(error["msg"].removeprefix("Value error, ") for error in exc.errors())
    return str(exc)


async def _send_updates(ws: WebSocket, hub: Hub) -> None:
    viewer = hub.join()
    try:
        while True:
            for text in await viewer.take():
                await ws.send_text(text)
    finally:
        hub.leave(viewer)


async def _obey(ws: WebSocket, engine: Engine, can_control: bool) -> None:
    while True:
        text = await ws.receive_text()
        try:
            if not can_control:
                raise ValueError(VIEW_ONLY)
            engine.submit(parse_command(text))
        except ValueError as exc:
            await ws.send_text(encode("refused", {"message": _explain(exc)}))


async def _answer(request: Request, engine: Engine) -> Response:
    """Obey one command from the command line, under the same rules as the page's."""
    if not (_same_site(request) and may_control(request)):
        return JSONResponse({"message": VIEW_ONLY}, status_code=HTTPStatus.FORBIDDEN)
    try:
        engine.submit(parse_command((await request.body()).decode()))
    except ValueError as exc:
        return JSONResponse({"message": _explain(exc)}, status_code=HTTPStatus.CONFLICT)
    return JSONResponse({})


def create_app(engine: Engine, hub: Hub, instance: str) -> ASGIApp:
    """Build the web application.

    Args:
        engine: Started and stopped with the application.
        hub: Where the engine publishes.
        instance: Identifies this run, so that `serve start` knows it reached the right server.

    Returns:
        The application, with its access rules applied.
    """

    async def index(_request: Request) -> Response:
        return FileResponse(STATIC / "index.html", headers=HEADERS)

    async def status(_request: Request) -> Response:
        return JSONResponse({"instance": instance})

    async def command(request: Request) -> Response:
        return await _answer(request, engine)

    async def live(ws: WebSocket) -> None:
        if not _same_site(ws):
            await ws.close(POLICY_VIOLATION)
            return
        await ws.accept()
        if hub.viewer_count >= MAX_VIEWERS:
            await ws.close(TRY_AGAIN_LATER, "Too many viewers")
            return
        can_control = may_control(ws)
        await ws.send_text(
            encode(
                "welcome",
                {"can_control": can_control, "spans_hz": SPANS_HZ, "rbws_hz": RBWS_HZ},
            )
        )
        async with anyio.create_task_group() as group:

            async def until_closed(work: Awaitable[None]) -> None:
                # Starlette raises RuntimeError when a send races with the close.
                with suppress(WebSocketDisconnect, RuntimeError):
                    await work
                group.cancel_scope.cancel()

            group.start_soon(until_closed, _send_updates(ws, hub))
            group.start_soon(until_closed, _obey(ws, engine, can_control))

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        hub.bind(asyncio.get_running_loop())
        engine.start()
        try:
            yield
        finally:
            hub.bind(None)
            await asyncio.to_thread(engine.stop)

    routes = [
        Route("/", index),
        Route("/api/status", status),
        Route("/api/command", command, methods=["POST"]),
        WebSocketRoute("/ws", live),
        Mount("/static", StaticFiles(directory=STATIC)),
    ]
    return HostGuard(Starlette(routes=routes, lifespan=lifespan))
