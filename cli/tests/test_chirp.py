"""Chirps: what reaches the chip, decoded with the datasheet's rules (SNAS740B, 7.6.80-7.6.107)."""

import json
from itertools import pairwise

import pytest

from radar_synth import cli
from radar_synth.commands import options
from radar_synth.synth import control as synth
from radar_synth.synth.chirp import ChirpRequest, plan_chirp
from radar_synth.synth.micropython import MicroPython

PFD_HZ = 100e6
RAMP_EN, OUT_FORCE = 1 << 15, 1 << 14


@pytest.fixture
def control(port):
    with MicroPython(port) as python:
        yield synth.Synth(python)


def request(freq_hz=5_800_000_000, bandwidth_hz=10_000_000, time_s=1e-3, **options):
    return ChirpRequest(freq_hz, bandwidth_hz, time_s, **options)


def signed(value, bits):
    return value - (1 << bits) if value >> (bits - 1) else value


def ramps(chip, divider=1):
    """Follow the two ramp segments from the registers in force when the ramp started."""
    r = chip._latched
    assert r[0] & RAMP_EN
    assert (r[38] << 16 | r[39]) == 2**32 - 1
    start, segments = chip.vco_hz() / divider, []
    ramp0 = (signed((r[98] >> 2) << 16 | r[99], 30), r[100], 1 + (r[98] & 1), bool(r[97] >> 15))
    ramp1 = (signed(r[102] << 16 | r[103], 30), r[104], 1 + (r[101] >> 6 & 1), bool(r[101] & 32))
    order = [ramp0, ramp1] if r[101] >> 4 & 1 else [ramp0]
    for increment, length, cycles, _reset in order:
        segments.append((increment * length * PFD_HZ / 2**24 / divider, length * cycles / PFD_HZ))
    return start, segments, order


def test_a_sawtooth_rises_from_the_start_and_jumps_back(control, board):
    state = control.chirp(request())
    start, [(rise, time_s)], [(*_, reset)] = ramps(board.synth)
    assert start == pytest.approx(5.8e9, abs=6)
    assert rise == pytest.approx(10e6, abs=300)
    assert time_s == pytest.approx(1e-3, rel=0.02)
    assert reset
    assert (state.locked, state.output_a, state.freq_hz) == (True, True, 5_800_000_000)
    assert state.chirp.stop_hz == pytest.approx(start + rise, abs=6)
    assert state.chirp.time_s == pytest.approx(time_s)
    assert not state.chirp.triangle


def test_a_centred_chirp_starts_half_the_bandwidth_below(control, board):
    control.chirp(request(centred=True))
    assert ramps(board.synth)[0] == pytest.approx(5.795e9, abs=6)


def test_a_triangle_returns_exactly_to_its_start(control, board):
    assert control.chirp(request(triangle=True)).chirp.triangle
    _, [(up, up_s), (down, down_s)], _ = ramps(board.synth)
    assert up == -down
    assert up_s == down_s
    assert board.synth.registers[105] >> 4 & 1 == 0  # ramp 1 leads back to ramp 0


def test_the_bandwidth_is_right_below_the_vco_range(control, board):
    control.chirp(request(2_400_000_000, 5_000_000))
    start, [(rise, _)], _ = ramps(board.synth, divider=2)
    assert start == pytest.approx(2.4e9, abs=6)
    assert rise == pytest.approx(5e6, abs=300)


def test_nothing_recalibrates_in_mid_sweep_and_the_limits_hold_the_sweep(control, board):
    control.chirp(request())
    r = board.synth._latched
    threshold = (r[78] >> 11 & 1) << 32 | r[79] << 16 | r[80]
    high = r[81] << 32 | r[82] << 16 | r[83]
    low = (r[84] << 32 | r[85] << 16 | r[86]) - 2**33
    assert 10.1e6 < threshold * PFD_HZ / 2**24 < 50e6
    assert 10.001e6 < high * PFD_HZ / 2**24 < 12e6
    assert -2e6 < low * PFD_HZ / 2**24 < 0
    assert not r[105] & 1 << 5  # automatic, not manual
    assert not r[96] >> 15  # no burst
    assert r[7] & OUT_FORCE
    assert r[60] == 0


@pytest.mark.parametrize("start_hz", [5_795_000_000, 5_763_456_789, 5_798_000_000])
def test_the_upper_limit_counts_the_starts_fraction(control, board, start_hz):
    """The datasheet measures it from the start, but the real chip then never leaves the start."""
    control.chirp(request(start_hz))
    r = board.synth._latched
    high_hz = (r[81] << 32 | r[82] << 16 | r[83]) * PFD_HZ / 2**24
    assert high_hz == pytest.approx(start_hz % PFD_HZ + 11e6, abs=300)


def test_rf_is_off_until_the_chirp_runs(control, board):
    control.chirp(request())
    assert not board.synth.emissions
    assert not board.synth.violations


def test_a_chirp_leaves_an_output_that_was_off_off(control):
    control.set_output(False)
    assert not control.chirp(request()).output_a


def test_rf_stays_off_and_nothing_ramps_without_lock(control, board):
    board.synth.stuck_unlocked = True
    state = control.chirp(request())
    assert (state.locked, state.output_a, state.chirp) == (False, False, None)
    assert not board.synth.registers[0] & RAMP_EN


@pytest.mark.parametrize("chirp", [request(), request(bandwidth_hz=200_000_000, wide=True)])
def test_tuning_returns_to_a_steady_tone(control, board, chirp):
    before = dict(board.synth.registers)
    control.chirp(chirp)
    state = control.tune(5_800_000_000)
    assert (state.chirp, state.output_a) == (None, True)
    assert not board.synth.emissions
    ramp_only = range(79, 107)  # these do nothing once the ramp is off
    after = {n: v for n, v in board.synth.registers.items() if n not in ramp_only}
    assert after == {n: v for n, v in before.items() if n not in ramp_only}


def test_the_output_and_power_can_change_during_a_chirp(control, board):
    control.chirp(request())
    calibrations = board.synth.calibrations
    assert control.set_power(20).chirp
    assert not control.set_output(False).output_a
    assert control.set_output(True).output_a
    assert board.synth.calibrations == calibrations


def test_reading_registers_does_not_disturb_a_chirp(control, board):
    control.chirp(request())
    calibrations = board.synth.calibrations
    values, state = control.registers([100])
    assert values == {100: board.synth.registers[100]}
    assert state.chirp
    assert state.output_a
    assert board.synth.calibrations == calibrations


def test_lock_is_judged_over_the_jump_back(control, board, monkeypatch):
    """The tuning voltage is out of range for a moment on each jump, as seen on the board."""
    control.chirp(request())
    read, blips = board.synth.read, iter([0, 0])
    monkeypatch.setattr(
        board.synth, "read", lambda n: next(blips, read(n)) if n == 110 else read(n))
    assert control.status().locked


def test_a_fast_wide_chirp_that_seldom_reads_as_locked_keeps_its_output(
    control, board, monkeypatch
):
    """The board read as unlocked up to 80 times in a row while it jumped and recalibrated."""
    read, looks = board.synth.read, 0

    def seldom(number):
        nonlocal looks
        if number != 110 or not board.synth.registers[0] >> 15:
            return read(number)
        looks += 1
        return read(number) if looks % 150 == 0 else 0

    monkeypatch.setattr(board.synth, "read", seldom)
    state = control.chirp(request(bandwidth_hz=200_000_000, wide=True))
    assert state.locked
    assert state.output_a
    assert control.status().locked
    _, state = control.registers([100])
    assert state.output_a


def test_a_chirp_that_loses_lock_is_reported(control, board):
    control.chirp(request())
    control.set_output(False)
    board.synth.stuck_unlocked = True
    assert not control.status().locked
    assert not control.set_output(True).output_a


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        (request(bandwidth_hz=10_000_001), "10 MHz"),
        (request(2_400_000_000, 5_000_001), "5 MHz"),
        (request(1_000_000_000, 2_500_001), "2.5 MHz"),
        (request(6_395_000_000), "6400 MHz"),
        (request(6_398_000_000, centred=True), "6400 MHz"),
        (request(3_199_000_000, 2_000_000), "3200 MHz"),
        (request(12_500_000, 10_000, centred=True), "12.5 MHz"),
        (request(time_s=1.32e-3), "1.31 ms"),
        (request(time_s=99e-6), "us"),
        (request(bandwidth_hz=100), "MHz/ms"),
    ],
)
def test_what_the_chip_cannot_do_never_reaches_it(control, board, bad, reason):
    before = dict(board.synth.registers)
    with pytest.raises(ValueError, match=reason):
        control.chirp(bad)
    assert board.synth.registers == before


@pytest.mark.parametrize("bandwidth_hz", [500_000, 1_000_000, 3_333_333, 10_000_000])
@pytest.mark.parametrize("time_s", [100e-6, 333e-6, 1e-3, 1.31e-3])
def test_rounding_keeps_the_bandwidth(bandwidth_hz, time_s):
    chirp = plan_chirp(request(bandwidth_hz=bandwidth_hz, time_s=time_s)).chirp
    assert chirp.stop_hz - chirp.start_hz == pytest.approx(bandwidth_hz, rel=1e-3)
    assert chirp.time_s <= 1.3108e-3


def test_faster_requests_give_faster_chirps():
    plans = [plan_chirp(request(time_s=t * 1e-6)) for t in range(1300, 100, -50)]
    rates = [plan.chirp.rate_hz_per_s for plan in plans]
    assert all(slow <= fast for slow, fast in pairwise(rates))


# --- wide sweeps ---------------------------------------------------------------------------


def threshold_hz(chip):
    r = chip._latched
    return ((r[78] >> 11 & 1) << 32 | r[79] << 16 | r[80]) * PFD_HZ / 2**24


def pause_s(chip):
    """Table 139, with the calibration clock at the 100 MHz reference."""
    r = chip._latched
    assert not r[1] & 7
    return (r[105] >> 6) * 2 ** (r[106] & 7) / 100e6


@pytest.mark.parametrize("triangle", [False, True])
def test_a_wide_sweep_recalibrates_on_the_way(control, board, triangle):
    state = control.chirp(request(bandwidth_hz=200_000_000, wide=True, triangle=triangle))
    start, [(rise, time_s), *_], _ = ramps(board.synth)
    assert start == pytest.approx(5.8e9, abs=6)
    assert rise == pytest.approx(200e6, rel=1e-3)
    assert time_s == pytest.approx(1e-3, rel=0.02)
    assert threshold_hz(board.synth) == pytest.approx(50e6, abs=6)
    assert 50e-6 <= pause_s(board.synth) < 60e-6
    assert state.chirp.recalibrate_hz == pytest.approx(50e6, abs=6)
    r = board.synth._latched
    assert (r[81] << 32 | r[82] << 16 | r[83]) * PFD_HZ / 2**24 == pytest.approx(201e6, rel=1e-3)
    assert not board.synth.emissions


@pytest.mark.parametrize(("start_hz", "smooth_hz"), [
    (3_200_000_000, 30_000_000), (3_700_000_000, 35_000_000),
    (4_300_000_000, 45_000_000), (5_800_000_000, 50_000_000),
])
def test_a_wide_sweep_stays_smooth_as_far_as_the_oscillator_reaches(
    control, board, start_hz, smooth_hz
):
    """The oscillator reaches less far in the lower bands: at 3.3 GHz the board stopped by 40."""
    assert control.chirp(request(start_hz, smooth_hz, wide=True)).chirp.recalibrate_hz is None
    assert threshold_hz(board.synth) > smooth_hz * 1.5
    beyond = control.chirp(request(start_hz, smooth_hz + 1_000_000, wide=True)).chirp
    assert beyond.recalibrate_hz == pytest.approx(smooth_hz, abs=6)


def test_wide_limits_shrink_with_the_output_divider(control, board):
    chirp = control.chirp(request(2_400_000_000, 100_000_000, wide=True)).chirp
    assert chirp.stop_hz - chirp.start_hz == pytest.approx(100e6, rel=1e-3)
    assert chirp.recalibrate_hz == pytest.approx(25e6, abs=6)
    with pytest.raises(ValueError, match="100 MHz"):
        control.chirp(request(2_400_000_000, 100_000_001, wide=True))


def test_asking_for_wide_does_not_change_a_narrow_chirp():
    assert plan_chirp(request(wide=True)) == plan_chirp(request())


def test_a_wide_sweep_must_be_asked_for(control):
    with pytest.raises(ValueError, match="--wide"):
        control.chirp(request(bandwidth_hz=20_000_000))
    with pytest.raises(ValueError, match="200 MHz"):
        control.chirp(request(bandwidth_hz=200_000_001, wide=True))


# --- command line --------------------------------------------------------------------------


def test_the_command_reports_what_the_chip_does(attached, board, capsys):
    assert cli.main(["synth", "chirp", "5.8G", "--bandwidth", "10M", "--rate", "10M/ms"]) == 0
    said = capsys.readouterr().out
    assert "5800.000000 to 5810.00005" in said
    assert "986.90 us" in said
    assert "10.133 MHz/ms" in said
    assert cli.main(["synth", "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["chirp"]["triangle"] is False
    assert cli.main(["synth", "freq", "5.8G"]) == 0
    assert "hirp" not in capsys.readouterr().out


@pytest.mark.parametrize("pace", [["--rate", "10G/s"], ["--rate", "0.01M/us"], ["--time", "1000us"],
                                  ["--time", "0.001s"]])
def test_rate_and_time_agree(pace, capsys):
    words = ["synth", "chirp", "5.8G", "--bandwidth", "10M", "--center", "--sim", *pace]
    assert cli.main(words) == 0
    assert "5795.000000 to 5805.00005" in (said := capsys.readouterr().out)
    assert "986.90 us" in said


@pytest.mark.parametrize("pace", [[], ["--rate", "10M"], ["--rate", "10M/h"], ["--time", "1"],
                                  ["--time", "-1ms"], ["--rate", "0/ms"], ["--time", "nanms"],
                                  ["--rate", "10M/ms", "--time", "1ms"]])
def test_a_missing_or_unclear_pace_is_a_usage_error(pace):
    with pytest.raises(SystemExit) as stopped:
        cli.main(["synth", "chirp", "5.8G", "--bandwidth", "10M", "--sim", *pace])
    assert stopped.value.code == 2


def test_an_impossible_chirp_says_why(capsys):
    words = ["synth", "chirp", "5.8G", "--bandwidth", "20M", "--time", "1ms", "--sim"]
    assert cli.main(words) == 2
    assert "10 MHz" in capsys.readouterr().err


def test_the_command_says_that_a_wide_sweep_pauses(capsys):
    words = ["synth", "chirp", "5.8G", "--time", "1ms", "--sim", "--wide", "--bandwidth"]
    assert cli.main([*words, "200M"]) == 0
    assert "recalibrating every 50 MHz" in capsys.readouterr().out
    assert cli.main([*words, "40M"]) == 0
    assert "recalibrating" not in capsys.readouterr().out


@pytest.mark.parametrize(("text", "seconds"), [("100us", 100e-6), ("1ms", 1e-3), ("0.1ms", 1e-4)])
def test_a_time_at_the_limit_is_read_exactly(text, seconds):
    assert options.duration(text) == seconds
