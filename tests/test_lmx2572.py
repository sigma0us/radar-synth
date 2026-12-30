import pytest
from fake_board import PIN_CE
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

MHZ = 1_000_000


# --- setup ---------------------------------------------------------------------------------


def test_setup_locks_and_outputs_5g8_on_port_a(pll, board):
    assert pll.setup() is True
    assert board.synth.rf_out_hz("A") == 5800 * MHZ
    assert board.synth.rf_out_hz("B") is None


def test_setup_can_use_port_b_and_another_frequency(pll, board):
    assert pll.setup(port="b", power=20, freq=2400 * MHZ) is True
    assert board.synth.rf_out_hz("B") == 2400 * MHZ
    assert board.synth.rf_out_hz("A") is None
    assert board.synth.field(45, 5, 0) == 20


def test_setup_never_radiates_before_lock(pll, board):
    pll.setup()
    assert board.synth.emissions == []


def test_retuning_never_radiates_before_lock(running, board):
    running.set_freq(3190 * MHZ)
    assert board.synth.emissions == []


def test_setup_leaves_rf_off_when_the_loop_does_not_lock(pll, board):
    board.synth.stuck_unlocked = True
    assert pll.setup() is False
    assert board.synth.field(44, 7, 6) == 0b11


def test_setup_calibrates_only_twice(pll, board):
    """Once for the datasheet's R125..R0 load and once for the requested frequency."""
    pll.setup()
    assert board.synth.calibrations == 2


def test_setup_rejects_an_unknown_port(pll):
    with pytest.raises(ValueError, match="[Pp]ort"):
        pll.setup(port="C")


# --- frequency planning --------------------------------------------------------------------


@pytest.mark.parametrize(
    "freq_mhz, core, divider",
    [
        (5800, 6, 1),
        (5870, 6, 1),
        (5700, 5, 1),
        (3200, 1, 1),
        (6400, 6, 1),
        (3190, 6, 2),
        (2400, 4, 2),
        (490, 2, 8),
        (12.5, 1, 256),
    ],
)
def test_set_freq_locks_on_the_datasheet_core(running, board, freq_mhz, core, divider):
    freq_hz = int(freq_mhz * MHZ)
    running.set_freq(freq_hz)
    assert running.wait_for_lock()
    assert board.synth.vco_core() == core
    assert board.synth.rf_out_hz("A") == freq_hz
    assert board.synth.vco_hz() == freq_hz * divider


@pytest.mark.parametrize(
    "start_mhz, stop_mhz", [(3210, 3190), (5700, 5790), (5190, 5250), (5870, 5800)]
)
def test_small_steps_across_a_core_boundary_relock(running, board, start_mhz, stop_mhz):
    running.set_freq(start_mhz * MHZ)
    assert running.wait_for_lock()
    running.set_freq(stop_mhz * MHZ)
    assert running.wait_for_lock()
    assert board.synth.rf_out_hz("A") == stop_mhz * MHZ


def test_set_freq_leaves_vco_calibration_unforced(running, board):
    for freq_mhz in (5870, 3300, 5000):
        running.set_freq(freq_mhz * MHZ)
        assert board.synth.field(20, 10, 10) == 0
        assert board.synth.field(8, 14, 14) == 0
        assert board.synth.field(8, 11, 11) == 0


@pytest.mark.parametrize(
    "freq_mhz, band, amplitude",
    [(3200, 131, 138), (5800, 141, 252), (6400, 27, 204)],
)
def test_partial_assist_follows_equations_5_and_6(running, board, freq_mhz, band, amplitude):
    running.set_freq(freq_mhz * MHZ)
    assert board.synth.field(78, 8, 1) == band
    assert board.synth.field(17, 8, 0) == amplitude


def test_set_freq_matches_the_datasheet_490_mhz_example(running, board):
    """SNAS740B section 8.2.2: 490 MHz from a 3920 MHz VCO with N = 39.2 and divide by 8."""
    running.set_freq(490 * MHZ)
    r = board.synth.registers
    numerator, denominator = r[42] << 16 | r[43], r[38] << 16 | r[39]
    assert r[36] == 39
    assert numerator * 10 == denominator * 2
    assert board.synth.field(75, 10, 6) == 3


@settings(
    max_examples=300, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(freq_hz=st.integers(12_500_000, 6_400_000_000))
def test_every_frequency_in_range_locks_to_the_exact_hertz(running, board, freq_hz):
    running.set_freq(freq_hz)
    assert running.wait_for_lock()
    # Compare in integers: N*DEN + NUM is the VCO frequency in Hz when DEN equals fPD.
    r = board.synth.registers
    assert r[38] << 16 | r[39] == 100_000_000
    vco_hz = (board.synth.field(34, 2, 0) << 16 | r[36]) * 100_000_000 + (r[42] << 16 | r[43])
    assert vco_hz % freq_hz == 0
    assert board.synth.violations == []


@pytest.mark.parametrize("freq_hz", [0, -1, 12_499_999, 6_400_000_001])
def test_set_freq_rejects_out_of_range(running, freq_hz):
    with pytest.raises(ValueError, match="12.5 MHz"):
        running.set_freq(freq_hz)


def test_set_freq_rejects_floats(running):
    """ESP32 floats are 32-bit, so 5.87e9 is already 128 Hz off before the driver sees it."""
    with pytest.raises(TypeError, match="integer"):
        running.set_freq(5.87e9)


def test_no_write_breaks_a_fixed_register_field(running, board):
    running.set_freq(5870 * MHZ)
    running.set_freq(2400 * MHZ, sync_en=True)
    running.set_pd_gain(8)
    running.set_output(enable_a=True, power_a=63, enable_b=True, power_b=63)
    assert board.synth.violations == []


# --- sync mode -----------------------------------------------------------------------------


@pytest.mark.parametrize("freq_mhz", [2400, 5800])
def test_sync_mode_is_activated_and_locks(running, board, freq_mhz):
    running.set_freq(freq_mhz * MHZ, sync_en=True)
    assert running.wait_for_lock()
    assert board.synth.field(0, 14, 14) == 1
    assert board.synth.field(58, 15, 15) == 0
    assert board.synth.rf_out_hz("A") == freq_mhz * MHZ


def test_leaving_sync_mode_ignores_the_sync_pins_again(running, board):
    running.set_freq(2400 * MHZ, sync_en=True)
    running.set_freq(2400 * MHZ)
    assert running.wait_for_lock()
    assert board.synth.field(0, 14, 14) == 0
    assert board.synth.field(58, 15, 15) == 1


# --- lock detect and readback --------------------------------------------------------------


def test_is_locked_does_not_disturb_the_loop(running, board):
    before = board.synth.calibrations
    assert running.is_locked() is True
    assert board.synth.calibrations == before


def test_is_locked_is_false_without_lock(running, board):
    board.synth.stuck_unlocked = True
    assert running.is_locked() is False


def test_is_locked_is_false_when_disabled(running, board):
    running.disable()
    assert board.level(PIN_CE) == 0
    assert running.is_locked() is False


def test_is_locked_works_while_readback_is_selected(running, board):
    running.enable_readback()
    board.clock.sleep_ms(5)
    before = board.synth.calibrations
    assert running.is_locked() is True
    assert board.synth.calibrations == before


def test_wait_for_lock_gives_up_at_the_timeout(running, board):
    board.synth.stuck_unlocked = True
    start = board.clock.now_ms
    assert running.wait_for_lock(timeout_ms=20) is False
    assert 20 <= board.clock.now_ms - start <= 25


def test_read_register_returns_chip_value_and_restores_lock_detect(running, board):
    assert running.read_register(36) == 58
    assert board.synth.field(0, 2, 2) == 1
    assert running.wait_for_lock()


def test_a_bad_read_does_not_reach_later_writes(running, board):
    board.synth.corrupt_reads = True
    running.read_register(14)
    board.synth.corrupt_reads = False
    running.set_pd_gain(5)
    assert board.synth.registers[14] == 0x1828


def test_dump_registers_switches_readback_once(running, board, capsys):
    before = board.synth.calibrations
    running.dump_registers()
    output = capsys.readouterr().out
    assert board.synth.calibrations == before + 2
    assert "R036=0x003A" in output
    assert "R125=0x2288" in output


def test_simple_register_dump_lists_every_register(running, capsys):
    running.simple_register_dump()
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 126
    assert lines[36] == "R036: 0x003A"


def test_trigger_calibration_reports_lock_and_core(running, board):
    result = running.trigger_calibration()
    assert result["success"] is True
    assert result["lock_status"] is True
    assert result["vco_num"] == 6
    assert result["time_ms"] < 100
    assert board.synth.field(0, 6, 5) == 0
    assert board.synth.field(0, 2, 2) == 1


def test_trigger_calibration_reports_failure(running, board):
    board.synth.stuck_unlocked = True
    result = running.trigger_calibration(timeout_ms=30)
    assert result["success"] is False
    assert result["lock_status"] is False


# --- reset and power -----------------------------------------------------------------------


def test_set_freq_after_reset_does_not_reset_again(running, board):
    running.reset()
    running.set_freq(5500 * MHZ)
    running.set_output_port(["A"])
    assert running.wait_for_lock()
    assert board.synth.rf_out_hz("A") == 5500 * MHZ


def test_reset_turns_the_outputs_off(running, board):
    running.reset()
    assert board.synth.field(44, 7, 6) == 0b11


def test_power_down_and_up_relocks(running, board):
    running.power_down()
    assert running.is_locked() is False
    running.power_down(enable=False)
    assert running.wait_for_lock()
    assert board.synth.rf_out_hz("A") == 5800 * MHZ


# --- reference path ------------------------------------------------------------------------


def test_pre_r_divider_reaches_the_chip(running, board):
    running.set_ref(pre_R=2)
    running.set_freq(5800 * MHZ)
    assert running.wait_for_lock()
    assert board.synth.field(12, 11, 0) == 2
    assert board.synth.pfd_hz() == 50 * MHZ
    assert board.synth.rf_out_hz("A") == 5800 * MHZ


def test_repeating_set_ref_with_the_doubler_does_not_compound(running, board):
    for _ in range(2):
        running.set_ref(doubler=True, R=2)
    running.set_freq(5870 * MHZ)
    assert running.wait_for_lock()
    assert running.pfd_freq == 100 * MHZ
    assert board.synth.rf_out_hz("A") == 5870 * MHZ


def test_mult_hi_follows_the_multiplier_output_not_the_pfd(running, board):
    running.set_ref(pre_R=5, multiplier=7, R=2)  # 140 MHz out of the multiplier, fPD 70 MHz.
    assert board.synth.field(9, 14, 14) == 1
    running.set_ref(pre_R=4, multiplier=4)  # Exactly 100 MHz does not count as high.
    assert board.synth.field(9, 14, 14) == 0


def test_differential_input_selects_the_datasheet_termination(running, board):
    """SNAS740B table 134: differential needs IPBUF_TYPE = 0 and IPBUF_TERM = 1."""
    running.set_ref(diff=True)
    assert board.synth.field(5, 12, 11) == 0b01
    running.set_ref()
    assert board.synth.field(5, 12, 11) == 0b10


@pytest.mark.parametrize(
    "kwargs",
    [
        {"multiplier": 2},
        {"multiplier": 8},
        {"doubler": True, "multiplier": 3},
        {"pre_R": 0},
        {"R": 256},
        {"R": 3},
        {"R": 25},
        {"multiplier": 3},
        {"pre_R": 10, "multiplier": 3},
    ],
)
def test_set_ref_rejects_settings_the_chip_cannot_use(running, kwargs):
    with pytest.raises(ValueError):
        running.set_ref(**kwargs)


def test_a_rejected_set_ref_changes_nothing(running, board):
    before = dict(board.synth.registers)
    with pytest.raises(ValueError):
        running.set_ref(R=3)
    assert board.synth.registers == before
    assert running.pfd_freq == 100 * MHZ


def test_set_freq_rejects_an_n_divider_below_the_minimum(running):
    running.set_ref(doubler=True)
    with pytest.raises(ValueError, match="N divider"):
        running.set_freq(3200 * MHZ)


# --- outputs -------------------------------------------------------------------------------


def test_changing_one_port_power_keeps_the_other_on(running, board):
    running.set_output_port(["A", "B"])
    running.set_output_power("A", 30)
    assert board.synth.field(44, 13, 8) == 30
    assert board.synth.rf_out_hz("A") == 5800 * MHZ
    assert board.synth.rf_out_hz("B") == 5800 * MHZ


def test_selecting_ports_keeps_their_power(running, board):
    running.set_output_power("A", 12)
    running.set_output_power("B", 34)
    running.set_output_port(["B"])
    assert board.synth.field(44, 13, 8) == 12
    assert board.synth.field(45, 5, 0) == 34
    assert board.synth.rf_out_hz("A") is None


def test_output_changes_do_not_recalibrate(running, board):
    before = board.synth.calibrations
    running.set_output(enable_a=False, power_a=1, enable_b=True, power_b=2)
    assert board.synth.calibrations == before
    assert board.synth.rf_out_hz("B") == 5800 * MHZ


@pytest.mark.parametrize("power", [-1, 64])
def test_output_power_is_range_checked(running, power):
    with pytest.raises(ValueError, match="0-63"):
        running.set_output_power("A", power)
    with pytest.raises(ValueError, match="0-63"):
        running.set_output(power_b=power)


@pytest.mark.parametrize("ports", [[], ["C"], ["A", "C"], "A"])
def test_set_output_port_rejects_bad_port_lists(running, ports):
    with pytest.raises(ValueError):
        running.set_output_port(ports)


# --- register helpers ----------------------------------------------------------------------


def test_pd_gain_round_trip(running, board):
    running.set_pd_gain(8)
    assert running.get_pd_gain() == 8
    assert board.synth.field(14, 6, 3) == 8
    with pytest.raises(ValueError, match="0-15"):
        running.set_pd_gain(16)


def test_set_bit_sets_and_clears(running, board):
    running.set_bit(7, 14, True)
    assert board.synth.field(7, 14, 14) == 1
    assert running.read_bit(7, 14) is True
    running.set_bit(7, 14, False)
    assert board.synth.field(7, 14, 14) == 0
