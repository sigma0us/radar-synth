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
