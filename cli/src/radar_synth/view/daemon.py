"""Run the server in the background, find it again and stop it."""

import os
import signal
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from radar_synth.view.schema import Command

LOCAL_HOST = "127.0.0.1"
EVERY_INTERFACE = "0.0.0.0"
START_TIMEOUT_S = 30.0
STOP_TIMEOUT_S = 20.0
SEND_TIMEOUT_S = 3.0
POLL_S = 0.1
# Reserved for documentation (RFC 5737). Connecting a UDP socket sends nothing.
ROUTE_PROBE = ("192.0.2.1", 9)


class ServeOptions(BaseModel):
    """Everything the background process needs. Radio fields match the command line's."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    freq: float
    gain: float | None = None
    atten: float | None = None
    radio: str = "pluto"
    sim: str | None = None
    uri: str | None = None
    serial: str | None = None
    ref: str | None = None
    port: int = Field(ge=1, le=65535)
    external: bool = False
    instance: str = Field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def host(self) -> str:
        """The address to listen on."""
        return EVERY_INTERFACE if self.external else LOCAL_HOST


class ServerRecord(BaseModel):
    """What `view stop` and `view status` need to know about a running server."""

    model_config = ConfigDict(frozen=True)

    pid: int
    instance: str
    host: str
    port: int
    urls: list[str]


def state_dir() -> Path:
    """Where the record and log live. One server at a time, since one radio serves it."""
    chosen = os.environ.get("RADAR_SYNTH_STATE_DIR")
    if chosen:
        return Path(chosen)
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(base) / "radar-synth"


def log_path() -> Path:
    """The background server's log."""
    return state_dir() / "server.log"


def _record_path() -> Path:
    return state_dir() / "server.json"


def write_record(record: ServerRecord) -> None:
    """Remember a server."""
    state_dir().mkdir(parents=True, exist_ok=True)
    _record_path().write_text(record.model_dump_json(indent=2) + "\n")


def read_record() -> ServerRecord | None:
    """The last server started, running or not."""
    try:
        return ServerRecord.model_validate_json(_record_path().read_text())
    except (FileNotFoundError, ValidationError):
        return None


def _is_alive(record: ServerRecord) -> bool:
    """Whether the process is still this server, not another that reused its number."""
    listing = subprocess.run(
        ["ps", "-ww", "-p", str(record.pid), "-o", "command="],
        capture_output=True,
        text=True,
        check=False,
    )
    return record.instance in listing.stdout


def running() -> ServerRecord | None:
    """The running server, if there is one."""
    record = read_record()
    return record if record and _is_alive(record) else None


def network_address() -> str:
    """This computer's address on the local network."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(ROUTE_PROBE)
            return str(probe.getsockname()[0])
        except OSError:
            return socket.gethostname()


def _urls(options: ServeOptions) -> list[str]:
    hosts = [LOCAL_HOST, network_address()] if options.external else [LOCAL_HOST]
    return [f"http://{host}:{options.port}" for host in hosts]


def _is_ready(options: ServeOptions) -> bool:
    try:
        reply = httpx.get(
            f"http://{LOCAL_HOST}:{options.port}/api/status", timeout=1, trust_env=False
        )
        return bool(reply.json().get("instance") == options.instance)
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def send(command: Command) -> bool:
    """Give the running server a command.

    Args:
        command: What to do.

    Returns:
        Whether there was a server to tell.

    Raises:
        RuntimeError: If the server refused, with its reason, or did not answer.
    """
    record = running()
    if record is None:
        return False
    url = f"http://{LOCAL_HOST}:{record.port}/api/command"
    body = command.model_dump_json()
    try:
        reply = httpx.post(url, content=body, timeout=SEND_TIMEOUT_S, trust_env=False)
        if reply.is_success:
            return True
        reason = str(reply.json()["message"])
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("it did not answer; stop it and start it again") from exc
    raise RuntimeError(reason)


def _last_log_line() -> str:
    lines = log_path().read_text(errors="replace").strip().splitlines()
    return lines[-1] if lines else "it gave no reason"


def start(options: ServeOptions) -> ServerRecord:
    """Start a server in the background and wait until it answers.

    Args:
        options: What to serve.

    Returns:
        The running server.

    Raises:
        RuntimeError: If one is already running, or this one could not start.
    """
    current = running()
    if current:
        raise RuntimeError(f"already running at {current.urls[0]}; use 'radar-synth view stop'")
    state_dir().mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-m", "radar_synth", "view", "run", options.model_dump_json()]
    with log_path().open("w") as log:
        child = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    record = ServerRecord(
        pid=child.pid,
        instance=options.instance,
        host=options.host,
        port=options.port,
        urls=_urls(options),
    )
    write_record(record)
    try:
        _wait_until_ready(child, options)
    except BaseException:
        child.kill()
        child.wait()
        _record_path().unlink(missing_ok=True)
        raise
    return record


def _wait_until_ready(child: subprocess.Popen[bytes], options: ServeOptions) -> None:
    deadline = time.monotonic() + START_TIMEOUT_S
    while not _is_ready(options):
        if child.poll() is not None:
            raise RuntimeError(f"the server did not start: {_last_log_line()}")
        if time.monotonic() > deadline:
            raise RuntimeError(f"the server did not answer in time; see {log_path()}")
        time.sleep(POLL_S)


def _signal(record: ServerRecord, number: signal.Signals) -> None:
    try:
        os.kill(record.pid, number)
    except ProcessLookupError:
        return


def _reap(pid: int) -> None:
    """Collect the server if this same process started it; otherwise there is nothing to do."""
    try:
        os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        return


def stop() -> bool:
    """Stop the running server.

    Returns:
        Whether there was one to stop.
    """
    record = running()
    if record:
        _signal(record, signal.SIGTERM)
        deadline = time.monotonic() + STOP_TIMEOUT_S
        while _is_alive(record):
            if time.monotonic() > deadline:
                _signal(record, signal.SIGKILL)
                deadline += STOP_TIMEOUT_S
            time.sleep(POLL_S)
            _reap(record.pid)
    _record_path().unlink(missing_ok=True)
    return record is not None
