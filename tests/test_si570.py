import pytest
from fake_board import SI570_ADDRESS
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

MHZ = 1_000_000


@pytest.fixture
def make_si570(board):
    from si570 import Si570  # noqa: PLC0415 - needs the fake machine module first

    return lambda **kwargs: Si570(board.machine.I2C(), SI570_ADDRESS, **kwargs)


def test_reads_back_the_startup_frequency(make_si570):
    oscillator = make_si570()
    oscillator.read_startup_configuration()
    assert oscillator.calculate_frequencies() == 100 * MHZ


def test_returning_to_100_mhz_gives_100_mhz(make_si570, board):
    oscillator = make_si570()
    oscillator.set_freq(125 * MHZ)
    assert board.si570.output_hz() == pytest.approx(125 * MHZ, rel=1e-9)
    oscillator.set_freq(100 * MHZ)
    assert board.si570.output_hz() == pytest.approx(100 * MHZ, rel=1e-9)


def test_set_freq_matches_the_datasheet_example(make_si570, board):
    """Section 3.1.1: 148.35 -> 148.5 MHz moves RFREQ from 0x2EBB04CE0 to 0x2EC71D666."""
    # HS_DIV = 9 (101b), N1 = 4 (stored as 3).
    board.si570.load({7: 0xA0, 8: 0xC2, 9: 0xEB, 10: 0xB0, 11: 0x4C, 12: 0xE0}, 148_350_000)
    make_si570(startup_freq=148_350_000).set_freq(148_500_000)
    assert [board.si570.registers[r] for r in range(7, 13)] == [0xA0, 0xC2, 0xEC, 0x71, 0xD6, 0x66]


@settings(
    max_examples=300, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(freq_hz=st.integers(10 * MHZ, 160 * MHZ))
def test_every_cmos_frequency_is_reachable(make_si570, board, freq_hz):
    make_si570().set_freq(freq_hz)
    hs_div, n1, _ = board.si570.dividers()
    assert hs_div in (4, 5, 6, 7, 9, 11)
    assert n1 == 1 or n1 % 2 == 0
    assert 4.85e9 <= board.si570.dco_hz() <= 5.67e9
    assert board.si570.output_hz() == pytest.approx(freq_hz, rel=1e-9)


@pytest.mark.parametrize("freq_hz", [9_999_999, 160_000_001])
def test_set_freq_rejects_out_of_range(make_si570, freq_hz):
    with pytest.raises(ValueError, match="10-160 MHz"):
        make_si570().set_freq(freq_hz)


def test_set_freq_rejects_floats(make_si570):
    with pytest.raises(TypeError, match="integer"):
        make_si570().set_freq(161.132812)


def test_set_freq_waits_for_the_output_to_settle(make_si570, board):
    oscillator = make_si570()
    oscillator.read_startup_configuration()
    start = board.clock.now_ms
    oscillator.set_freq(125 * MHZ)
    assert board.clock.now_ms - start >= 10


def test_dump_register_shows_registers_and_frequency(make_si570, capsys):
    make_si570().dump_register()
    output = capsys.readouterr().out
    assert "R7=0x22" in output
    assert "100000000 Hz" in output
