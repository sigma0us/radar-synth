"""Finding one sweep of a chirp in a capture, and measuring it."""

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from radar_synth.analysis import sweeps
from radar_synth.radio.base import Capture
from radar_synth.radio.sim import chirp_offset
from radar_synth.synth.chirp import Chirp

START = 5.8e9
RATE = 20e6
FAST = Chirp(START, START + 10e6, 100e-6, triangle=False)
SHAPES = [
    FAST,
    Chirp(START, START + 10e6, 100e-6, triangle=True),
    Chirp(START, START + 10e6, 987e-6, triangle=False),
    Chirp(START, START + 1e6, 100e-6, triangle=False),
    Chirp(START, START + 1e6, 1.3e-3, triangle=True),
]


def record(chirp, began=0.3, error_hz=0.0, noise=1e-3, periods=sweeps.PERIODS, level=0.1):
    """A capture in which a sweep starts after ``began`` periods."""
    rate = RATE if chirp.stop_hz - chirp.start_hz > 5e6 else 4e6
    period = sweeps.period_s(chirp)
    t = np.arange(round(periods * period * rate)) / rate
    middle = (chirp.start_hz + chirp.stop_hz) / 2
    freq = chirp.start_hz + chirp_offset(chirp, t - began * period) + error_hz - middle
    rng = np.random.default_rng(1)
    iq = level * np.exp(2j * np.pi * np.cumsum(freq) / rate)
    iq += noise * (rng.standard_normal(len(t)) + 1j * rng.standard_normal(len(t)))
    return Capture(iq.astype(np.complex64), rate, middle, 0, 20, "test")


@pytest.mark.parametrize("chirp", SHAPES)
@pytest.mark.parametrize("began", [0.0, 0.02, 0.5, 0.97])
def test_a_sweep_is_found_wherever_the_capture_began(chirp, began):
    sweep = sweeps.find(record(chirp, began), chirp)
    period = sweeps.period_s(chirp)
    cycles = sweep.start_s / period - began
    assert abs(cycles - round(cycles)) * period < 0.01 * chirp.time_s
    assert sweep.start_s >= 0
    assert sweep.start_s + period <= sweeps.PERIODS * period
    assert sweep.period_s == pytest.approx(period, rel=1e-3)
    assert sweep.rate_hz_per_s == pytest.approx(chirp.rate_hz_per_s, rel=5e-3)


@settings(max_examples=25, deadline=None)
@given(began=st.floats(0, 1), triangle=st.booleans(), error=st.floats(-2e5, 2e5))
def test_a_reference_error_moves_the_frequency_and_not_the_timing(began, triangle, error):
    chirp = Chirp(START, START + 10e6, 100e-6, triangle)
    sweep = sweeps.find(record(chirp, began, error), chirp)
    assert sweep.start_hz - START == pytest.approx(error, abs=6e4)
    assert sweep.stop_hz - FAST.stop_hz == pytest.approx(error, abs=6e4)


def test_noise_alone_is_not_a_sweep():
    with pytest.raises(sweeps.NoSweepError, match="No matching sweep"):
        sweeps.find(record(FAST, level=0), FAST)


def test_a_steady_tone_is_named_as_one():
    cap = record(FAST)
    steady = 0.1 * np.exp(2j * np.pi * 1e6 * np.arange(len(cap.iq)) / cap.rate)
    cap = Capture(steady.astype(np.complex64), cap.rate, cap.freq_hz, 0, 20, "test")
    with pytest.raises(sweeps.NoSweepError, match="steady"):
        sweeps.find(cap, FAST)


@pytest.mark.parametrize(
    "other",
    [
        Chirp(START, START + 10e6, 140e-6, triangle=False),
        Chirp(START, START + 5e6, 100e-6, triangle=False),
        Chirp(START, START + 10e6, 100e-6, triangle=True),
    ],
)
def test_a_different_chirp_is_not_accepted(other):
    with pytest.raises(sweeps.NoSweepError):
        sweeps.find(record(other), FAST)


def test_a_gap_in_the_samples_is_noticed():
    cap = record(FAST, periods=4)
    gap = slice(3500, 3700)  # 10 us
    cut = Capture(np.delete(cap.iq, gap), cap.rate, cap.freq_hz, 0, 20, "test")
    with pytest.raises(sweeps.NoSweepError):
        sweeps.find(cut, FAST)


def test_too_short_a_capture_is_refused():
    with pytest.raises(sweeps.NoSweepError, match="short"):
        sweeps.find(record(FAST, periods=1.5), FAST)


def test_a_sawtooth_settles_and_dips_below_its_start():
    result = sweeps.measure(sweeps.find(record(FAST), FAST))
    assert 3e-6 < result.settling_s < 15e-6
    assert result.dip_hz == pytest.approx(2.4e6, rel=0.2)
    assert result.straightness_hz < 20e3


def test_a_triangle_neither_settles_nor_dips():
    chirp = SHAPES[1]
    result = sweeps.measure(sweeps.find(record(chirp), chirp))
    assert result.settling_s is None
    assert result.dip_hz is None
    assert result.straightness_hz < 20e3
    assert len(result.error_hz) == len(result.times_s)
    assert result.times_s[-1] == pytest.approx(200e-6, rel=0.02)


def test_a_bend_in_the_sweep_shows_in_the_error():
    cap = record(FAST, 0, noise=1e-4)
    t = np.arange(len(cap.iq)) / cap.rate
    leg = np.mod(t, FAST.time_s) / FAST.time_s
    bend = np.cumsum(200e3 * np.sin(4 * np.pi * leg)) / cap.rate
    bent = Capture((cap.iq * np.exp(2j * np.pi * bend)).astype(np.complex64),
                   cap.rate, cap.freq_hz, 0, 20, "test")
    result = sweeps.measure(sweeps.find(bent, FAST))
    assert result.straightness_hz > 50e3


def test_the_level_is_measured_across_the_sweep():
    result = sweeps.measure(sweeps.find(record(FAST), FAST))
    assert result.level_dbfs == pytest.approx(-20, abs=0.5)
    assert result.level_freqs_hz[0] >= START
    assert result.level_freqs_hz[-1] == pytest.approx(FAST.stop_hz, abs=0.5e6)


@pytest.mark.parametrize("chirp", SHAPES)
def test_the_map_follows_the_sweep(chirp):
    sweep = sweeps.find(record(chirp), chirp)
    span = 1.5 * (chirp.stop_hz - chirp.start_hz)
    picture = sweeps.time_frequency(sweep, span)
    rows, columns = picture.level_db.shape
    assert rows == sweeps.MAP_ROWS
    assert columns >= sweeps.MIN_MAP_COLUMNS
    times = (np.arange(rows) + 0.5) / rows * sweeps.period_s(chirp)
    found = picture.start_hz + picture.step_hz * picture.level_db.argmax(axis=1)
    settled = np.mod(times, chirp.time_s) > 0.3 * chirp.time_s
    settled &= np.mod(times, chirp.time_s) < 0.9 * chirp.time_s
    phase = np.mod(times, 2 * chirp.time_s)
    leg = chirp.time_s - np.abs(phase - chirp.time_s) if chirp.triangle else times
    expected = chirp.start_hz + chirp.rate_hz_per_s * leg
    assert np.abs(found - expected)[settled].max() < 0.03 * (chirp.stop_hz - chirp.start_hz)
    assert picture.level_db.max() == pytest.approx(-20, abs=3)


@pytest.mark.parametrize("off_by", [-0.08, 0.08])
def test_a_poor_first_estimate_of_a_turn_is_corrected(off_by):
    chirp = SHAPES[1]
    t = np.arange(12_000) / RATE
    freq = chirp.start_hz + chirp_offset(chirp, t - 50e-6)
    start = sweeps._at_turn(freq, t, chirp, 50e-6 + off_by * chirp.time_s)
    assert start == pytest.approx(50e-6, abs=0.1e-6)


def test_the_period_is_measured_and_not_assumed():
    actual = Chirp(START, START + 10e6, 100.5e-6, triangle=False)
    assert sweeps.find(record(actual), FAST).period_s == pytest.approx(100.5e-6, abs=0.1e-6)


@pytest.mark.parametrize("chirp", SHAPES[:4])
@pytest.mark.parametrize("periods", [2.3, 5.5, 12.3, 20.6])
def test_any_number_of_sweeps_may_be_captured(chirp, periods):
    """A receiver's shortest capture can hold many fast sweeps."""
    sweep = sweeps.find(record(chirp, 0.4, periods=periods), chirp)
    assert sweep.period_s == pytest.approx(sweeps.period_s(chirp), rel=1e-3)


def test_averaging_sweeps_lowers_the_noise_and_keeps_what_repeats():
    sweep = sweeps.find(record(FAST, noise=2e-3, periods=17.2), FAST)
    one, many = (sweeps.measure(sweep, count) for count in (1, 16))
    assert many.straightness_hz == pytest.approx(one.straightness_hz / 4, rel=0.4)
    assert many.dip_hz == pytest.approx(one.dip_hz, rel=0.1)
    assert many.settling_s == pytest.approx(one.settling_s, abs=2e-6)


def test_a_repeating_bend_survives_averaging():
    cap = record(FAST, 0, noise=2e-3, periods=17.2)
    t = np.arange(len(cap.iq)) / cap.rate
    leg = np.mod(t, FAST.time_s) / FAST.time_s
    bend = np.cumsum(50e3 * np.sin(20 * np.pi * leg)) / cap.rate
    bent = Capture((cap.iq * np.exp(2j * np.pi * bend)).astype(np.complex64),
                   cap.rate, cap.freq_hz, 0, 20, "test")
    result = sweeps.measure(sweeps.find(bent, FAST), 16, 4)
    assert result.straightness_hz == pytest.approx(50e3 / 2**0.5, rel=0.1)


def test_finer_detail_averages_over_less_time():
    sweep = sweeps.find(record(FAST, noise=2e-3), FAST)
    usual, fine = (sweeps.measure(sweep, 1, detail) for detail in (1, 4))
    assert usual.averaged_s == pytest.approx(1e-6)
    assert fine.averaged_s == pytest.approx(0.25e-6)
    assert fine.straightness_hz > 2 * usual.straightness_hz


@pytest.mark.parametrize("chirp", SHAPES)
def test_long_captures_stay_aligned_when_the_sweep_time_is_a_little_off(chirp):
    """The page may say 100 us when the chip does 99.86."""
    said = Chirp(chirp.start_hz, chirp.stop_hz, chirp.time_s * 1.0014, chirp.triangle)
    sweep = sweeps.find(record(chirp, 0.4, periods=33.2), said)
    assert sweep.chirp == said
    assert sweep.period_s == pytest.approx(sweeps.period_s(chirp), rel=1e-5)
    result = sweeps.measure(sweep, 32)
    assert result.straightness_hz < 0.01 * (chirp.stop_hz - chirp.start_hz)


def test_no_more_sweeps_are_averaged_than_were_captured():
    sweep = sweeps.find(record(FAST, 0.5, periods=5.2), FAST)
    assert sweep.count == 4
    sweeps.measure(sweep, 64)
    sweeps.time_frequency(sweep, 15e6, 64)


def test_an_averaged_map_has_steadier_noise_at_the_same_level():
    sweep = sweeps.find(record(FAST, periods=17.2), FAST)
    one, many = (sweeps.time_frequency(sweep, 15e6, count).level_db for count in (1, 16))
    corner = np.s_[180:240, :60]  # away from the sweep
    assert many[corner].std() < one[corner].std() / 2
    assert many.max() == pytest.approx(one.max(), abs=0.5)


def test_finer_detail_sharpens_the_map_in_time():
    sweep = sweeps.find(record(FAST), FAST)

    def width(detail):
        """How long the sweep takes to cross one frequency, in rows."""
        level = sweeps.time_frequency(sweep, 15e6, 1, detail).level_db
        jump = level[:, -5]  # only the jump back passes so far above the sweep's end
        return np.count_nonzero(jump > jump.max() - 10)

    assert width(4) < width(1)


@pytest.mark.parametrize("chirp", SHAPES[:4])
@pytest.mark.parametrize("seed", range(4))
def test_averaged_sweeps_lie_on_the_fitted_line(chirp, seed):
    """An error in the learned sweep time must not add up over many sweeps."""
    clean = record(chirp, 0.4, noise=0, periods=65.2)
    rng = np.random.default_rng(seed)
    noise = 4e-3 * (rng.standard_normal(len(clean.iq)) + 1j * rng.standard_normal(len(clean.iq)))
    cap = Capture((clean.iq + noise).astype(np.complex64), clean.rate, clean.freq_hz, 0, 20, "t")
    sweep = sweeps.find(cap, chirp)
    one, many = (sweeps.measure(sweep, count) for count in (1, 64))
    middle = slice(len(many.error_hz) * 4 // 10, len(many.error_hz) * 9 // 20)
    assert abs(many.error_hz[middle].mean()) < 0.0005 * (chirp.stop_hz - chirp.start_hz)
    if not chirp.triangle:
        assert many.settling_s < one.settling_s + 0.1 * chirp.time_s


# --- how often the signal really repeats -------------------------------------------------------


def without(cap, seconds, at_s):
    """The same capture with some samples lost."""
    first = round(at_s * cap.rate)
    iq = np.delete(cap.iq, slice(first, first + round(seconds * cap.rate)))
    return Capture(iq, cap.rate, cap.freq_hz, 0, 20, "test")


@pytest.mark.parametrize("chirp", SHAPES)
@pytest.mark.parametrize("error", [-0.2, -0.02, 0.012, 0.05, 0.3])
def test_a_wrong_sweep_time_is_measured(chirp, error):
    slower = Chirp(chirp.start_hz, chirp.stop_hz, chirp.time_s * (1 + error), chirp.triangle)
    seen = sweeps.repetition(record(slower, periods=6), chirp)
    assert seen.period_s == pytest.approx(sweeps.period_s(slower), rel=3e-3)
    assert seen.even


@pytest.mark.parametrize("chirp", SHAPES)
@pytest.mark.parametrize("lost", [0.03, 0.05, 0.2])
def test_lost_samples_do_not_change_the_time_but_show_as_uneven(chirp, lost):
    period = sweeps.period_s(chirp)
    cap = without(record(chirp, periods=6), lost * chirp.time_s, 2.4 * period)
    seen = sweeps.repetition(cap, chirp)
    assert seen.period_s == pytest.approx(period, rel=3e-3)
    assert not seen.even


@pytest.mark.parametrize("chirp", SHAPES)
@pytest.mark.parametrize("at", [0.4, 5.5, 13.2, 19.1])
def test_one_gap_shows_however_long_the_capture(chirp, at):
    period = sweeps.period_s(chirp)
    cap = without(record(chirp, periods=20), 0.02 * chirp.time_s, at * period)
    assert not sweeps.repetition(cap, chirp).even
    assert sweeps.repetition(record(chirp, periods=20), chirp).even


def test_a_weak_signal_still_repeats_evenly():
    seen = sweeps.repetition(record(FAST, periods=6, level=6e-4 * 20, noise=1e-3), FAST)
    assert seen.even


def test_noise_does_not_repeat():
    assert sweeps.repetition(record(FAST, level=0, periods=6), FAST) is None


def test_a_steady_tone_has_its_own_error():
    cap = record(FAST)
    steady = np.full(len(cap.iq), 0.1, np.complex64)
    with pytest.raises(sweeps.SteadyError):
        sweeps.find(Capture(steady, cap.rate, cap.freq_hz, 0, 20, "test"), FAST)
