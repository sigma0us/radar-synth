"""A simulated board on USB, running the repository's real firmware."""

import contextlib
import importlib
import io
import sys
import time
import traceback
from pathlib import Path

import pytest

from radar_synth.commands import devices
from radar_synth.synth.serial_link import LinkTimeout

ROOT = Path(__file__).resolve().parents[2]


class FakeRepl:
    """A board's serial port, speaking MicroPython's raw REPL protocol."""

    def __init__(self, namespace):
        self.namespace = namespace
        self.outgoing = bytearray(b"stale output from before\r\n>>> ")
        self.pending = bytearray()
        self.raw = False
        self.closed = False
        self.silent = False

    def write(self, data):
        for byte in data:
            if self.silent:
                continue
            if byte == 0x01:
                self.raw = True
                self.pending.clear()
                self.outgoing += b"raw REPL; CTRL-B to exit\r\n>"
            elif byte == 0x02:
                self.raw = False
            elif byte == 0x04:
                assert self.raw, "Ctrl-D outside raw mode restarts the board"
                self._execute()
            elif self.raw:
                self.pending.append(byte)

    def _execute(self):
        code, printed, error = self.pending.decode(), io.StringIO(), ""
        self.pending.clear()
        try:
            with contextlib.redirect_stdout(printed):
                exec(code, self.namespace)  # noqa: S102 - this is what the board does
        except Exception:
            error = traceback.format_exc()
        reply = f"OK{printed.getvalue()}\x04{error}\x04>".replace("\n", "\r\n")
        self.outgoing += reply.encode()

    def read_exact(self, count, timeout_s):
        if len(self.outgoing) < count:
            raise LinkTimeout("nothing arrived")
        data = bytes(self.outgoing[:count])
        del self.outgoing[:count]
        return data

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def state_dir(tmp_path, monkeypatch):
    """Keep every test away from a live view that is really running on this computer."""
    monkeypatch.setenv("RADAR_SYNTH_STATE_DIR", str(tmp_path / "state"))
    return tmp_path / "state"


@pytest.fixture(params=[False, True], ids=["older_board", "switched_supply"])
def board(monkeypatch, request):
    """Each kind of simulated board after the firmware's own main.py has started it."""
    monkeypatch.syspath_prepend(str(ROOT / "tests"))
    monkeypatch.syspath_prepend(str(ROOT / "firmware"))
    fake = importlib.import_module("fake_board").FakeBoard(request.param)
    monkeypatch.setitem(sys.modules, "machine", fake.machine)
    for name in ("sleep_ms", "sleep", "ticks_ms", "ticks_diff"):
        monkeypatch.setattr(time, name, getattr(fake.clock, name), raising=False)
    for module in ("board", "si570", "lmx2572"):
        monkeypatch.delitem(sys.modules, module, raising=False)
    fake.globals = {"__name__": "__main__"}
    with contextlib.redirect_stdout(io.StringIO()):
        exec((ROOT / "firmware" / "main.py").read_text(), fake.globals)  # noqa: S102
    yield fake
    for module in ("board", "si570", "lmx2572"):
        sys.modules.pop(module, None)


@pytest.fixture
def port(board):
    return FakeRepl(board.globals)


@pytest.fixture
def attached(monkeypatch, port):
    """The simulated board as the only one on USB."""
    monkeypatch.setattr(devices, "find_board", lambda: "/dev/fake")
    monkeypatch.setattr(devices, "SerialLink", lambda _name: port)
