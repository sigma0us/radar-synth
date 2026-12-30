"""The synth commands, run against the real firmware on the repository's simulated board."""

import contextlib
import importlib
import io
import json
import sys
import time
import traceback
from pathlib import Path

import pytest

from synthscope import cli, synth, synth_command
from synthscope.micropython import MicroPython
from synthscope.radio import RadioError
from synthscope.serial_link import LinkTimeout

ROOT = Path(__file__).resolve().parents[3]
BOOT_HZ = 5_800_000_000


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


@pytest.fixture
def board(monkeypatch):
    """The simulated board after the firmware's own main.py has started it."""
    monkeypatch.syspath_prepend(str(ROOT / "tests"))
    monkeypatch.syspath_prepend(str(ROOT / "firmware"))
    fake = importlib.import_module("fake_board").FakeBoard()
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
def control(port):
    with MicroPython(port) as python:
        yield synth.Synth(python)


def test_status_reads_the_state_without_recalibrating(control, board):
    before = board.synth.calibrations
    state = control.status()
    assert state == synth.State(
        locked=True, freq_hz=BOOT_HZ, power=50, output_a=True, output_b=False
    )
    assert board.synth.calibrations == before


@pytest.mark.parametrize(
    "freq_hz", [12_500_000, 490_000_000, 2_453_000_001, 3_199_999_999, 5_800_000_123, 6_400_000_000]
)
def test_tuning_is_exact_and_keeps_the_output_on(control, board, freq_hz):
    state = control.tune(freq_hz)
    assert (state.locked, state.freq_hz, state.output_a) == (True, freq_hz, True)
    assert board.synth.rf_out_hz("A") == pytest.approx(freq_hz, abs=0.01)
    assert not board.synth.emissions


def test_tuning_leaves_an_output_that_was_off_off(control):
    control.set_output(False)
    assert not control.tune(5_700_000_000).output_a


def test_tuning_leaves_rf_off_when_lock_fails(control, board):
    board.synth.stuck_unlocked = True
    state = control.tune(5_700_000_000)
    assert (state.locked, state.output_a, state.output_b) == (False, False, False)
    assert board.synth.field(44, 7, 6) == 0b11


def test_tuning_quietens_output_b_too(control, board):
    board.globals["pll"].set_output_port(["A", "B"])
    assert control.tune(5_700_000_000).output_b
    board.synth.stuck_unlocked = True
    assert not control.tune(5_600_000_000).output_b


@pytest.mark.parametrize("freq_hz", [12_499_999, 6_400_000_001])
def test_an_impossible_frequency_never_reaches_the_board(control, board, freq_hz):
    before = dict(board.synth.registers)
    with pytest.raises(ValueError, match="12.5 MHz to 6.4 GHz"):
        control.tune(freq_hz)
    assert board.synth.registers == before


def test_the_output_switches_without_recalibrating(control, board):
    before = board.synth.calibrations
    assert not control.set_output(False).output_a
    assert board.synth.rf_out_hz("A") is None
    assert control.set_output(True).output_a
    assert board.synth.rf_out_hz("A") == BOOT_HZ
    assert board.synth.calibrations == before


def test_the_output_stays_off_without_lock(control, board):
    control.set_output(False)
    board.synth.stuck_unlocked = True
    assert not control.set_output(True).output_a


def test_power_changes_only_the_power(control, board):
    state = control.set_power(20)
    assert (state.power, state.output_a, state.freq_hz) == (20, True, BOOT_HZ)
    assert board.synth.field(44, 13, 8) == 20


def test_registers_come_from_the_chip_and_lock_returns(control, board):
    values, state = control.registers(range(36, 46))
    assert values == {n: board.synth.registers[n] for n in range(36, 46)}
    assert state.locked
    assert state.output_a
    assert not board.synth.emissions


def test_registers_leave_rf_off_if_lock_does_not_return(control, board):
    board.synth.stuck_unlocked = True
    assert not control.registers([0])[1].output_a


def test_a_board_without_the_firmware_is_refused(board):
    with MicroPython(FakeRepl({})) as python, pytest.raises(RadioError, match="firmware"):
        synth.Synth(python).status()


def test_a_board_error_is_reported(port):
    with MicroPython(port) as python, pytest.raises(RadioError, match="ValueError: no"):
        python.run("raise ValueError('no')")


def test_a_silent_board_is_reported_and_the_port_closed(port):
    port.silent = True
    with pytest.raises(RadioError, match="MicroPython prompt"), MicroPython(port):
        pass
    assert port.closed


def test_the_board_is_left_at_its_normal_prompt(port):
    with MicroPython(port):
        assert port.raw
    assert not port.raw
    assert port.closed


# --- command line --------------------------------------------------------------------------


@pytest.fixture
def attached(monkeypatch, port):
    """The simulated board as the only one on USB."""
    monkeypatch.setattr(synth_command, "find_port", lambda: "/dev/fake")
    monkeypatch.setattr(synth_command, "SerialLink", lambda _name: port)


def test_commands_drive_the_board(attached, board, capsys):
    assert cli.main(["synth", "freq", "5.7G"]) == 0
    assert "5700.000000 MHz" in capsys.readouterr().out
    assert board.synth.rf_out_hz("A") == 5_700_000_000
    assert cli.main(["synth", "off"]) == 0
    assert board.synth.rf_out_hz("A") is None


def test_status_as_json(attached, capsys):
    assert cli.main(["synth", "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "locked": True, "freq_hz": BOOT_HZ, "power": 50, "output_a": True, "output_b": False
    }


def test_no_lock_is_a_failure(attached, board, capsys):
    board.synth.stuck_unlocked = True
    assert cli.main(["synth", "freq", "5.7G"]) == 1
    assert "NOT locked" in capsys.readouterr().out


def test_registers_print_in_hex(attached, board, capsys):
    assert cli.main(["synth", "registers", "44"]) == 0
    captured = capsys.readouterr()
    assert f"R44 0x{board.synth.registers[44]:04X}" in captured.out.splitlines()
    assert "interrupts lock" in captured.err


def test_simulation_needs_no_board(capsys):
    assert cli.main(["synth", "freq", "2.4G", "--sim"]) == 0
    assert "2400.000000 MHz" in capsys.readouterr().out
    assert cli.main(["synth", "registers", "36-38", "--sim"]) == 0


@pytest.mark.parametrize(
    "words",
    [["freq", "7G"], ["freq", "5.8000000001G"], ["freq", "nanG"], ["power", "64"],
     ["registers", "120-126"], ["registers", "9-3"]],
)
def test_bad_values_are_usage_errors(words):
    with pytest.raises(SystemExit) as stopped:
        cli.main(["synth", *words, "--sim"])
    assert stopped.value.code == 2


def _usb(device, vid=0x303A, pid=0x4001):
    return type("Port", (), {"device": device, "vid": vid, "pid": pid})()


def test_the_only_micropython_board_is_found(monkeypatch):
    ports = [_usb("/dev/pluto", 0x0456, 0xB673), _usb("/dev/board")]
    monkeypatch.setattr(synth_command.list_ports, "comports", lambda: ports)
    assert synth_command.find_port() == "/dev/board"


@pytest.mark.parametrize("devices", [[], ["/dev/a", "/dev/b"]])
def test_an_unclear_choice_of_board_is_refused(monkeypatch, devices):
    monkeypatch.setattr(synth_command.list_ports, "comports", lambda: list(map(_usb, devices)))
    with pytest.raises(RadioError, match="--port"):
        synth_command.find_port()
