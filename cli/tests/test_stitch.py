"""Putting a chirp too wide for one capture back together from several."""

from dataclasses import replace

import numpy as np
import pytest

from radar_synth.analysis import stitch
from radar_synth.analysis.sweeps import NoSweepError
from radar_synth.radio import sim
from radar_synth.radio.sim import PAUSE_S, SimReceiver, chirp_offset
from radar_synth.synth.chirp import Chirp, recalibration_hz

START = 5.79e9


def wide(bandwidth=200e6, time_s=1.25e-3, triangle=True, start=START):
    return Chirp(start, start + bandwidth, time_s, triangle, recalibration_hz(start, bandwidth))


def record(chirp, produced=None, count=1, mode="locked"):
    rx = SimReceiver(mode)
    rx.command(produced or chirp)
    layout = stitch.plan(chirp)
    seconds = stitch.seconds_for(chirp, count)
    return layout, [rx.burst(c, stitch.RATE_HZ, seconds, 20) for c in layout.centres_hz]


def pauses(chirp):
    """How many the simulated synth makes in one period."""
    one_way = np.ceil((chirp.stop_hz - chirp.start_hz) / chirp.recalibrate_hz) - 1
    return one_way * (2 if chirp.triangle else 1)


SHAPES = [
    wide(),
    wide(triangle=False),
    wide(time_s=100e-6),
    wide(20e6),
    wide(11e6, 1.31e-3),
    wide(100e6, start=3.21e9),
    wide(100e6, start=2.4e9),
    wide(193e6),
    wide(55e6, triangle=False),
]


@pytest.mark.parametrize("chirp", SHAPES)
def test_the_whole_sweep_is_put_back_together(chirp):
    layout, captures = record(chirp)
    result = stitch.stitch(captures, layout, chirp)
    ramps = chirp.time_s * (2 if chirp.triangle else 1)
    lost = pauses(chirp) * PAUSE_S if chirp.recalibrate_hz else 0
    assert result.complete
    assert result.period_s == pytest.approx(ramps + lost, abs=0.5e-6)
    assert result.rate_hz_per_s == pytest.approx(chirp.rate_hz_per_s, rel=0.01)
    assert result.seen_to_hz == pytest.approx(chirp.stop_hz, abs=1.5e6)


@pytest.mark.parametrize("chirp", SHAPES)
def test_every_slice_lands_at_its_time_and_frequency(chirp):
    layout, captures = record(chirp)
    result = stitch.stitch(captures, layout, chirp)
    rows, columns = result.level_db.shape
    shown = result.start_hz + result.step_hz * np.arange(columns)
    into = (np.arange(rows) + 0.5) / rows * result.period_s
    # Follow the way up: the first moment at which each frequency is reached.
    travelled = np.arange(3e6, chirp.stop_hz - chirp.start_hz - 3e6, 1.7e6)
    every = chirp.recalibrate_hz
    halts = np.floor(travelled / every) if every else np.zeros(len(travelled))
    due = travelled / chirp.rate_hz_per_s + halts * PAUSE_S
    clear = np.ones(len(travelled), bool)
    if every:  # The two sides of a pause share a row or two.
        clear = np.abs(np.mod(travelled + every / 2, every) - every / 2) > 3e6
    row_hz = result.period_s / rows * chirp.rate_hz_per_s
    for offset, moment in zip(travelled[clear], due[clear], strict=True):
        row = np.argmin(np.abs(into - moment))
        strongest = shown[result.level_db[row].argmax()]
        assert strongest == pytest.approx(chirp.start_hz + offset, abs=1.5e6 + 2 * row_hz)


def test_no_boundary_falls_on_a_pause_on_the_way_up():
    for chirp in SHAPES:
        layout = stitch.plan(chirp)
        if chirp.recalibrate_hz:
            boundaries = np.array(layout.boundaries_hz) - chirp.start_hz
            far = np.abs(np.mod(boundaries + chirp.recalibrate_hz / 2, chirp.recalibrate_hz)
                         - chirp.recalibrate_hz / 2)
            assert far.min() > stitch.CROSSING_HZ + 1e6


@pytest.mark.parametrize("start", [5.8e9, 5.93e9])
@pytest.mark.parametrize("bandwidth", np.arange(11e6, 200e6, 7e6))
def test_the_slices_cover_the_sweep_and_stay_in_range(start, bandwidth):
    if start + bandwidth > 6e9:
        bandwidth = 6e9 - start
    chirp = wide(bandwidth, start=start)
    layout = stitch.plan(chirp)
    assert layout.centres_hz[0] == start
    assert max(layout.centres_hz) <= 6e9
    assert layout.centres_hz[-1] + stitch.EDGE_HZ >= chirp.stop_hz
    assert np.diff(layout.centres_hz).max() <= stitch.MAX_STEP_HZ + 1
    assert layout.boundaries_hz[-1] + stitch.CROSSING_HZ < chirp.stop_hz


def test_an_oscillator_that_sticks_is_not_shown_as_a_whole_sweep(monkeypatch):
    """As the board did without recalibration: it stopped 86 MHz up."""
    asked = replace(wide(), recalibrate_hz=None)
    monkeypatch.setattr(sim, "chirp_offset", lambda *args: np.minimum(chirp_offset(*args), 86e6))
    layout, captures = record(asked)
    result = stitch.stitch(captures, layout, asked)
    assert not result.complete
    assert result.seen_to_hz == pytest.approx(asked.start_hz + 86e6, abs=2e6)


@pytest.mark.parametrize(("produced", "mode"), [
    (5.8e9, "locked"),
    (wide(), "absent"),
    (wide(time_s=0.5e-3), "locked"),
    (wide(time_s=1e-3), "locked"),
    (wide(time_s=1.25e-3, start=5.5e9), "locked"),
])
def test_anything_but_the_sweep_asked_for_is_refused(produced, mode):
    layout, captures = record(wide(), produced, mode=mode)
    with pytest.raises(NoSweepError, match="No matching sweep"):
        stitch.stitch(captures, layout, wide())


def test_a_crossing_that_is_still_settling_lines_up_too(monkeypatch):
    """Near the start, the board's fastest sweep runs up to 57% off its rate."""
    def unsettled(*args):
        offset = chirp_offset(*args)
        return offset - 0.8e6 * np.sin(2 * np.pi * offset / 10e6) * (offset < 10e6)

    monkeypatch.setattr(sim, "chirp_offset", unsettled)
    chirp = wide(time_s=100e-6)
    layout, captures = record(chirp)
    result = stitch.stitch(captures, layout, chirp)
    assert result.complete
    assert result.rate_hz_per_s == pytest.approx(chirp.rate_hz_per_s, rel=0.02)


@pytest.mark.parametrize(("bandwidth", "late_s"), [(50e6, 13e-6), (30e6, 8e-6), (200e6, 13e-6)])
def test_a_fast_sawtooth_that_starts_late_is_put_together_too(monkeypatch, bandwidth, late_s):
    """After a 50 MHz jump the board waits, then catches up at about 7 times the rate."""
    def late(chirp, t):
        phase = np.mod(t, chirp.time_s)
        line = chirp.rate_hz_per_s * phase
        caught_up = np.minimum(line, 7 * chirp.rate_hz_per_s * (phase - late_s))
        return np.where(phase < late_s, -2.4e6 + 1e6 * phase / late_s, caught_up)

    monkeypatch.setattr(sim, "chirp_offset", late)
    chirp = replace(wide(bandwidth, 100e-6, triangle=False), recalibrate_hz=None)
    layout, captures = record(chirp)
    result = stitch.stitch(captures, layout, chirp)
    assert result.complete
    assert result.period_s == pytest.approx(100e-6, abs=0.1e-6)
    shown = result.start_hz + result.step_hz * np.arange(stitch.COLUMNS)
    for share in (0.4, 0.7, 0.9):
        strongest = shown[result.level_db[round(share * stitch.ROWS)].argmax()]
        assert strongest == pytest.approx(START + share * bandwidth, abs=1.5e6)
    early = result.level_db[round(0.04 * stitch.ROWS)]
    assert shown[early.argmax()] == pytest.approx(START - 2e6, abs=1.5e6)


@pytest.mark.parametrize("triangle", [False, True])
def test_pauses_that_vary_from_sweep_to_sweep_do_not_spoil_the_join(monkeypatch, triangle):
    """On the board, one sweep took 330 us and the next 341 us."""
    chirp = wide(200e6, 100e-6, triangle)
    levels = [0, 50e6, 50e6, 100e6, 100e6, 150e6, 150e6, 200e6]
    if triangle:
        levels += [150e6, 150e6, 100e6, 100e6, 50e6, 50e6]
    rng = np.random.default_rng(4)
    levels = np.tile(levels, 3000)
    steps = np.abs(np.diff(levels)) / chirp.rate_hz_per_s
    pause = steps == 0
    steps[pause] = rng.choice([50e-6, 53e-6, 61e-6], pause.sum())
    if not triangle:
        steps[7::8] = 1e-6  # the jump back
    times = np.concatenate([[0], np.cumsum(steps)])
    monkeypatch.setattr(sim, "chirp_offset", lambda _, t: np.interp(t, times, levels))
    layout, captures = record(chirp)
    result = stitch.stitch(captures, layout, chirp)
    assert result.complete
    shown = result.start_hz + result.step_hz * np.arange(stitch.COLUMNS)
    into = (np.arange(stitch.ROWS) + 0.5) / stitch.ROWS * result.period_s
    leg = 25e-6
    first = result.level_db[into < leg]
    line = np.abs(shown - START - chirp.rate_hz_per_s * into[into < leg][:, None]) < 2e6
    assert np.all(np.where(line, first, -200).max(axis=1) > first.max() - 6)
    # Before that, the end of a longer sweep may still show too.
    top = shown[result.level_db[(into > leg) & (into < 0.98 * (100e-6 + 3 * 50e-6))].argmax(axis=1)]
    assert np.all(np.diff(top) > -4e6)  # it only climbs
    assert top[-1] > START + 150e6


def test_a_sweep_that_first_settles_after_a_pause_is_followed_too(monkeypatch):
    """The fastest sweeps of the lower bands recalibrate before they have settled."""
    chirp = wide(100e6, 100e-6, triangle=True)
    sweep = [0, 50e6, 50e6, 100e6, 50e6, 50e6]
    levels = np.tile(sweep, 3000)
    steps = np.abs(np.diff(levels)) / chirp.rate_hz_per_s
    steps[steps == 0] = 55e-6
    steps[0 :: len(sweep)] /= 1.5  # it catches up all the way to the first pause
    times = np.concatenate([[0], np.cumsum(steps)])
    monkeypatch.setattr(sim, "chirp_offset", lambda _, t: np.interp(t, times, levels))
    layout, captures = record(chirp)
    result = stitch.stitch(captures, layout, chirp)
    assert result.complete
    shown = result.start_hz + result.step_hz * np.arange(stitch.COLUMNS)
    top = shown[result.level_db.argmax(axis=1)]
    into = (np.arange(stitch.ROWS) + 0.5) / stitch.ROWS * result.period_s
    expected = START + np.interp(into, times, levels)
    assert np.median(np.abs(top - expected)) < 3e6
    assert np.all(np.abs(np.diff(top)) < 4e6)


def test_the_vco_whipping_past_during_a_pause_is_ignored(monkeypatch):
    """At 3.2 GHz it crossed a boundary up to four times in each recalibration."""
    chirp = replace(wide(50e6, 100e-6, triangle=False), recalibrate_hz=30e6)
    points = [(0, 0), (60, 30)]  # us, MHz
    for blip in range(4):
        points += [(65 + 9 * blip, 30), (66 + 9 * blip, 12), (69 + 9 * blip, 42),
                   (70 + 9 * blip, 30)]
    points += [(115, 30), (120, 27), (130, 37.5), (155, 50), (156, 0), (206, 0)]
    times, levels = np.array(points).T * [[1e-6], [1e6]]
    monkeypatch.setattr(
        sim, "chirp_offset", lambda _, t: np.interp(np.mod(t, times[-1]), times, levels))
    layout, captures = record(chirp)
    result = stitch.stitch(captures, layout, chirp)
    assert result.complete
    shown = result.start_hz + result.step_hz * np.arange(stitch.COLUMNS)
    into = (np.arange(stitch.ROWS) + 0.5) / stitch.ROWS * result.period_s
    top = shown[result.level_db.argmax(axis=1)]
    settled = (into < 58e-6) | (into > 132e-6) & (into < 152e-6)
    expected = START + np.interp(into, times, levels)
    assert np.abs(top - expected)[settled].max() < 2e6


def test_the_line_is_even_along_its_length():
    chirp = wide(50e6)  # no pauses
    layout, captures = record(chirp)
    result = stitch.stitch(captures, layout, chirp)
    along = result.level_db.max(axis=1)[5:170]
    assert along.max() - along.min() < 2.5


def test_averaging_uses_the_sweeps_the_captures_hold():
    chirp = wide(50e6, 200e-6)
    layout, captures = record(chirp, count=4)
    one, four = (stitch.stitch(captures, layout, chirp, count) for count in (1, 4))
    assert (one.averaged, four.averaged) == (1, 4)
    noise_only = np.s_[: stitch.ROWS // 10, stitch.COLUMNS // 2 :]
    assert four.level_db[noise_only].std() < 0.7 * one.level_db[noise_only].std()


def test_the_level_is_flat_for_a_steady_level():
    chirp = wide()
    layout, captures = record(chirp)
    result = stitch.stitch(captures, layout, chirp)
    assert result.level_freqs_hz[0] < START + 1e6
    assert result.level_freqs_hz[-1] > START + 198e6
    assert np.median(result.levels_dbfs) == pytest.approx(-15, abs=0.5)
    assert np.std(result.levels_dbfs) < 0.7


def test_the_receivers_tilt_is_removed_but_a_change_along_the_sweep_is_kept():
    chirp = wide()
    layout, captures = record(chirp)
    tilted = []
    for number, cap in enumerate(captures):
        iq = np.convolve(cap.iq, [1, -0.15j], "same") * 10 ** (-0.2 * number / 20)
        tilted.append(replace(cap, iq=iq.astype(np.complex64)))
    result = stitch.stitch(tilted, layout, chirp)
    along = (result.level_freqs_hz - START) / 1e6
    slope, _ = np.polyfit(along, result.levels_dbfs, 1)
    assert slope * 200 == pytest.approx(-4, abs=0.3)  # 0.2 dB for every 10 MHz
    rest = result.levels_dbfs - np.polyval(np.polyfit(along, result.levels_dbfs, 1), along)
    untilted = stitch.stitch(captures, layout, chirp)
    assert rest.std() < untilted.levels_dbfs.std() + 0.15
