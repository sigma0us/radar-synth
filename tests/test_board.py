import runpy
from pathlib import Path

from fake_board import INTERNAL_REF_HZ, PIN_REF_EN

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
