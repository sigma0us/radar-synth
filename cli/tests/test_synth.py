"""The synth commands, run against the real firmware on the repository's simulated board."""

import json

import pytest
from conftest import FakeRepl

from radar_synth import cli
from radar_synth.commands import devices
from radar_synth.synth import control as synth
from radar_synth.synth.micropython import MicroPython
from radar_synth.synth.serial_link import BoardError

BOOT_HZ = 5_800_000_000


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


def test_rf_off_shows_in_the_status(control, board):
    board.globals["rf_off"]()
    state = control.status()
    assert (state.locked, state.output_a, state.output_b) == (False, False, False)


def test_tuning_after_rf_off_is_refused_until_rf_on(control, board):
    board.globals["rf_off"]()
    with pytest.raises(BoardError, match="the synthesizer is off"):
        control.tune(5_700_000_000)
    assert board.backfed == set()
    assert board.globals["rf_on"]()
    assert control.tune(5_700_000_000).locked


def test_a_board_without_the_firmware_is_refused(board):
    with MicroPython(FakeRepl({})) as python, pytest.raises(BoardError, match="firmware"):
        synth.Synth(python).status()


def test_a_board_error_is_reported(port):
    with MicroPython(port) as python, pytest.raises(BoardError, match="ValueError: no"):
        python.run("raise ValueError('no')")


def test_a_silent_board_is_reported_and_the_port_closed(port):
    port.silent = True
    with pytest.raises(BoardError, match="MicroPython prompt"), MicroPython(port):
        pass
    assert port.closed


def test_the_board_is_left_at_its_normal_prompt(port):
    with MicroPython(port):
        assert port.raw
    assert not port.raw
    assert port.closed


# --- command line --------------------------------------------------------------------------


def test_commands_drive_the_board(attached, board, capsys):
    assert cli.main(["synth", "freq", "5.7G"]) == 0
    assert "5700.000000 MHz" in capsys.readouterr().out
    assert board.synth.rf_out_hz("A") == 5_700_000_000
    assert cli.main(["synth", "off"]) == 0
    assert board.synth.rf_out_hz("A") is None


def test_status_as_json(attached, capsys):
    assert cli.main(["synth", "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "locked": True, "freq_hz": BOOT_HZ, "power": 50, "output_a": True, "output_b": False,
        "chirp": None,
    }


def test_no_lock_is_a_failure(attached, board, capsys):
    board.synth.stuck_unlocked = True
    assert cli.main(["synth", "freq", "5.7G"]) == 1
    assert "NOT locked" in capsys.readouterr().out


def test_registers_print_in_hex(attached, board, capsys):
    assert cli.main(["synth", "registers", "44"]) == 0
    captured = capsys.readouterr()
    assert f"R44 0x{board.synth.registers[44]:04X}" in captured.out.splitlines()
    assert "interrupted lock" in captured.err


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
    monkeypatch.setattr(devices.list_ports, "comports", lambda: ports)
    assert devices.find_board() == "/dev/board"


@pytest.mark.parametrize("names", [[], ["/dev/a", "/dev/b"]])
def test_an_unclear_choice_of_board_is_refused(monkeypatch, names):
    monkeypatch.setattr(devices.list_ports, "comports", lambda: list(map(_usb, names)))
    with pytest.raises(BoardError, match="--board"):
        devices.find_board()
