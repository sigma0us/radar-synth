import runpy
from pathlib import Path

import pytest
from fake_board import (
    INTERNAL_REF_HZ,
    PIN_CE,
    PIN_REF_EN,
    PIN_RF_SUPPLY,
    RF_CONTROL_PINS,
    RF_SUPPLY_STARTUP_MS,
)

MAIN = Path(__file__).parent.parent / "firmware" / "main.py"


def test_enabling_the_reference_gives_100_mhz_at_oscin(board):
    import board as pins  # noqa: PLC0415 - needs the fake machine module first

    assert board.reference_hz() == 0
    pins.enable_internal_reference()
    assert board.level(PIN_REF_EN) == 1
    assert board.reference_hz() == INTERNAL_REF_HZ


def test_importing_board_leaves_the_uart_pins_alone(board):
    """TXD0 and RXD0 are GPIO43 and GPIO44; GPIO7 and GPIO8 control the reference."""
    import board as pins  # noqa: PLC0415 - needs the fake machine module first

    assert (pins.UART0_TX.number, pins.UART0_RX.number) == (43, 44)
    assert 43 not in board.configured
    assert 44 not in board.configured


def test_main_boots_to_a_locked_5g8_output(board, capsys):
    runpy.run_path(str(MAIN), run_name="__main__")
    assert board.synth.rf_out_hz("A") == 5_800_000_000
    assert board.synth.emissions == []
    assert "locked" in capsys.readouterr().out


def test_main_reports_a_failed_lock(board, capsys):
    board.synth.stuck_unlocked = True
    runpy.run_path(str(MAIN), run_name="__main__")
    assert "NOT locked" in capsys.readouterr().out


def test_heartbeat_toggles_the_led(board):
    runpy.run_path(str(MAIN), run_name="__main__")
    before = board.level(1)
    board.heartbeat(None)
    assert board.level(1) != before


@pytest.fixture
def firmware(board):
    """What the board's prompt offers after main.py has started it."""
    return runpy.run_path(str(MAIN), run_name="__main__")


def test_importing_board_keeps_the_rf_section_off(board):
    import board as pins  # noqa: F401, PLC0415 - needs the fake machine module first

    assert board.level(PIN_RF_SUPPLY) == 0
    assert not any(board.level(pin) for pin in RF_CONTROL_PINS)


def test_starting_up_never_drives_an_unpowered_chip(firmware, board):
    assert board.level(PIN_RF_SUPPLY) == 1
    assert board.backfed == set()


def test_the_supply_is_not_restarted_when_already_on(board):
    import board as pins  # noqa: PLC0415 - needs the fake machine module first

    pins.turn_on_rf_supply()
    before = board.clock.now_ms
    assert before >= RF_SUPPLY_STARTUP_MS
    pins.turn_on_rf_supply()
    assert board.clock.now_ms == before


def test_rf_off_stops_the_output_on_either_board(firmware, board):
    firmware["rf_off"]()
    assert board.synth.rf_out_hz("A") is None
    assert board.level(PIN_CE) == 0
    assert board.level(PIN_RF_SUPPLY) == 0
    assert board.reference_hz() == 0


def test_rf_off_leaves_every_control_line_low(firmware, board):
    firmware["rf_off"]()
    assert [pin for pin in RF_CONTROL_PINS if board.level(pin)] == []
    assert board.backfed == set()


def test_rf_off_twice_is_harmless(firmware, board):
    firmware["rf_off"]()
    firmware["rf_off"]()
    assert board.backfed == set()


def test_rf_on_sets_the_synthesizer_up_again(firmware, board):
    firmware["pll"].set_freq(4_000_000_000)
    firmware["rf_off"]()
    assert firmware["rf_on"]() is True
    assert board.synth.rf_out_hz("A") == 5_800_000_000
    assert board.synth.emissions == []
    assert board.synth.violations == []
    assert board.backfed == set()


def test_rf_on_keeps_the_same_driver_object(firmware, board):
    """The command line controls the board through ``pll``."""
    pll = firmware["pll"]
    firmware["rf_off"]()
    firmware["rf_on"]()
    pll.set_freq(5_700_000_000)
    assert pll.wait_for_lock()
    assert board.synth.rf_out_hz("A") == 5_700_000_000


def test_rf_on_does_not_disturb_a_running_output(firmware, board):
    firmware["pll"].set_freq(5_700_000_000)
    firmware["pll"].wait_for_lock()
    before = board.synth.calibrations
    assert firmware["rf_on"]() is True
    assert board.synth.calibrations == before
    assert board.synth.rf_out_hz("A") == 5_700_000_000


def test_tuning_after_rf_off_is_refused(firmware, board):
    firmware["rf_off"]()
    with pytest.raises(RuntimeError, match="off"):
        firmware["pll"].set_freq(5_700_000_000)
    with pytest.raises(RuntimeError, match="off"):
        firmware["pll"].read_register(0)
    assert board.backfed == set()
    assert firmware["rf_on"]() is True
