"""Puts one sweep of a wide chirp together from captures of a part each. No hardware access.

The chirp repeats, but each capture begins at a moment of its own. Neighbouring slices overlap, so
the sweep crosses the boundary between them in both, and that crossing lines one up with the next.
"""

import itertools
import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from radar_synth.analysis import dsp, sweeps
from radar_synth.analysis.sweeps import NoSweepError
from radar_synth.radio.base import Capture
from radar_synth.synth.chirp import Chirp

type Floats = NDArray[np.float64]

RATE_HZ = 20e6  # of every slice
MAX_STEP_HZ = 10e6  # between slices
EDGE_HZ = 7.5e6  # how far from its middle a slice is used, with room for reference errors
CROSSING_HZ = 1.5e6  # either side of a boundary, where the sweep is timed
MAX_PAUSE_S = 80e-6  # for each recalibration; the board took 50 to 62 us
MIN_PERIODS = 2.2  # sure to hold two crossings of every frequency, to time the period
SPARE_PERIODS = 1.2
DURATION_TOLERANCE, RATE_TOLERANCE = 0.25, 0.1  # of a crossing
# Just after a pause a fast sweep has yet to settle: at 2 GHz/ms the board was 57% off. Both slices
# see the same, so such a crossing still lines them up.
ROUGH_DURATION_TOLERANCE, ROUGH_RATE_TOLERANCE = 0.45, 0.7
PERIOD_TOLERANCE = 0.01
SMOOTHING_FRACTION = 0.1  # of half a crossing
MIN_SMOOTHING, MAX_SMOOTHING = 3, 16  # samples
PRESENT_DB = -15  # below the strongest, and still the synth
TOP_PERCENTILE = 99.5
ROWS, COLUMNS = 360, 640
WINDOW_FACTOR = 1.5  # as in sweeps.time_frequency
OVERLAPPING = 4  # spectra over each sample; with 2, the line dims by 4 dB between them
LEVEL_STEP_HZ = 0.5e6
MIN_LEVEL_SAMPLES = 8
MIN_SLICES_FOR_TILT = 3  # whole ones, to tell the receiver from the synth
MIN_POWER = 1e-12


@dataclass(frozen=True, slots=True)
class Layout:
    """Where to capture."""

    centres_hz: tuple[float, ...]
    boundaries_hz: tuple[float, ...]  # between each slice and the next


@dataclass(frozen=True, slots=True)
class Stitched:
    """One period of the chirp: level against frequency, across, and time, down."""

    start_hz: float  # of the first column
    step_hz: float
    level_db: Floats
    period_s: float  # with any pauses
    rate_hz_per_s: float  # between pauses
    seen_to_hz: float  # the highest frequency seen
    complete: bool  # whether the sweep was followed to its end
    averaged: int
    level_freqs_hz: Floats
    levels_dbfs: Floats  # without the receiver's own tilt across each capture


@dataclass(frozen=True, slots=True)
class _Crossings:
    """When the sweep rises through one frequency."""

    times_s: Floats
    rates_hz_per_s: Floats


@dataclass(frozen=True, slots=True)
class _Slice:
    """What one capture shows of the sweep."""

    lower: _Crossings  # at the boundary with the slice below
    upper: _Crossings
    top_hz: float
    level_freqs_hz: Floats
    levels_dbfs: Floats


NOTHING = _Crossings(np.zeros(0), np.zeros(0))


def plan(chirp: Chirp) -> Layout:
    """Choose the slices.

    Args:
        chirp: The sweep to cover, wider than ``MAX_STEP_HZ``.

    Returns:
        Slices whose boundaries keep clear of the pauses on the way up, where the frequency
        wanders. Pauses fall on the middles of slices instead.
    """
    every = chirp.recalibrate_hz or MAX_STEP_HZ
    step = every / math.ceil(every / MAX_STEP_HZ)
    bandwidth = chirp.stop_hz - chirp.start_hz
    last = max(1, math.ceil((bandwidth - EDGE_HZ) / step))
    centres = [min(chirp.start_hz + n * step, chirp.stop_hz) for n in range(last + 1)]
    boundaries = [chirp.start_hz + (n + 0.5) * step for n in range(last)]
    return Layout(tuple(centres), tuple(boundaries))


def longest_period_s(chirp: Chirp) -> float:
    """An upper limit for the time from one sweep to the next, with every pause."""
    pauses = 0
    if chirp.recalibrate_hz:  # The jump back of a sawtooth may pause too.
        pauses = 2 * math.ceil((chirp.stop_hz - chirp.start_hz) / chirp.recalibrate_hz)
    return sweeps.period_s(chirp) + pauses * MAX_PAUSE_S


def seconds_for(chirp: Chirp, count: int) -> float:
    """How long each capture must be, to average so many sweeps."""
    return max(MIN_PERIODS, count + SPARE_PERIODS) * longest_period_s(chirp)


def _smooth[T: np.inexact](values: NDArray[T], count: int) -> NDArray[T]:
    return np.convolve(values, np.ones(count) / count, "same").astype(values.dtype)


def _smoothing(chirp: Chirp) -> int:
    samples = round(SMOOTHING_FRACTION * CROSSING_HZ / chirp.rate_hz_per_s * RATE_HZ)
    return min(MAX_SMOOTHING, max(MIN_SMOOTHING, samples))


def _track(cap: Capture, count: int) -> tuple[Floats, Floats]:
    """Frequency and power between each pair of samples, averaged over so many of them."""
    steps = _smooth(cap.iq[1:] * np.conj(cap.iq[:-1]), count)
    return cap.freq_hz + np.angle(steps) / (2 * np.pi) * cap.rate, np.abs(steps).astype(float)


def _crossings(freq: Floats, present: NDArray[np.bool_], at_hz: float, chirp: Chirp) -> _Crossings:
    near = present & (np.abs(freq - at_hz) < CROSSING_HZ)
    edges = np.flatnonzero(np.diff(np.concatenate([[False], near, [False]]).astype(int)))
    due = 2 * CROSSING_HZ / chirp.rate_hz_per_s * RATE_HZ
    clean, rough = [], []
    for first, end in itertools.batched(edges, 2, strict=True):
        duration_error = abs((end - first) / due - 1)
        if duration_error > ROUGH_DURATION_TOLERANCE:
            continue
        moments = (np.arange(first, end) + 0.5) / RATE_HZ
        middle = moments.mean()
        rate, there = np.polyfit(moments - middle, freq[first:end] - at_hz, 1)
        rate_error = abs(rate / chirp.rate_hz_per_s - 1)
        if duration_error < DURATION_TOLERANCE and rate_error < RATE_TOLERANCE:
            clean.append((middle - there / rate, rate))
        elif rate_error < ROUGH_RATE_TOLERANCE:
            rough.append((middle - there / rate, rate))
    found = np.array(clean or rough).reshape(-1, 2)
    return _Crossings(found[:, 0], found[:, 1])


def _levels(freq: Floats, power: Floats, low: float, high: float) -> tuple[Floats, Floats]:
    """Median power in each step of frequency."""
    freqs, levels = [], []
    for at in np.arange(low, high - LEVEL_STEP_HZ / 2, LEVEL_STEP_HZ):
        inside = power[(freq >= at) & (freq < at + LEVEL_STEP_HZ)]
        if len(inside) >= MIN_LEVEL_SAMPLES:
            freqs.append(at + LEVEL_STEP_HZ / 2)
            levels.append(10 * math.log10(max(float(np.median(inside)), MIN_POWER)))
    return np.array(freqs), np.array(levels)


def _without_tilt(slices: list[_Slice], layout: Layout) -> tuple[Floats, Floats]:
    """Join the levels, less the tilt across the receiver's band, which repeats in every slice.

    A steady change along the whole sweep is the synth's, or the receiver's at that frequency, and
    stays.
    """
    freqs = np.concatenate([s.level_freqs_hz for s in slices])
    levels = np.concatenate([s.levels_dbfs for s in slices])
    whole = slices[1:-1]  # the ends hold only part of their band
    if len(whole) < MIN_SLICES_FOR_TILT or any(not len(s.levels_dbfs) for s in whole):
        return freqs, levels
    means = [float(s.levels_dbfs.mean()) for s in whole]
    middles = np.array(layout.centres_hz[1 : len(slices) - 1])
    slope = float(np.polyfit(middles - middles[0], means, 1)[0])
    offsets, shapes = [], []
    for part, middle, mean in zip(whole, middles, means, strict=True):
        offset = part.level_freqs_hz - middle
        offsets.append(offset)
        shapes.append(part.levels_dbfs - mean - slope * offset)
    place, at = np.unique(np.round(np.concatenate(offsets)), return_inverse=True)
    shape = np.bincount(at, np.concatenate(shapes)) / np.bincount(at)
    centres = np.concatenate([
        np.full(len(s.level_freqs_hz), centre)
        for s, centre in zip(slices, layout.centres_hz, strict=False)])
    return freqs, levels - np.interp(freqs - centres, place, shape)


def _examine(captures: list[Capture], layout: Layout, chirp: Chirp) -> list[_Slice]:
    count = _smoothing(chirp)
    half = dsp.USABLE_FRACTION * RATE_HZ / 2
    strongest = max(float(_smooth(np.abs(cap.iq) ** 2, count).max()) for cap in captures)
    limits = (chirp.start_hz, *layout.boundaries_hz, chirp.stop_hz)
    slices = []
    for number, cap in enumerate(captures):
        freq, power = _track(cap, count)
        present = power > strongest * 10 ** (PRESENT_DB / 10)
        present &= np.abs(freq - cap.freq_hz) < half
        first, last = number == 0, number == len(captures) - 1
        low, high = limits[number], limits[number + 1]
        seen = freq[present]
        slices.append(_Slice(
            NOTHING if first else _crossings(freq, present, low, chirp),
            NOTHING if last else _crossings(freq, present, high, chirp),
            float(np.percentile(seen, TOP_PERCENTILE)) if len(seen) else chirp.start_hz,
            *_levels(seen, power[present], low, high),
        ))
    return slices


def _period(slices: list[_Slice], chirp: Chirp) -> float:
    gaps = np.concatenate([np.diff(c.times_s) for s in slices for c in (s.lower, s.upper)])
    shortest = sweeps.period_s(chirp) * (1 - PERIOD_TOLERANCE)
    longest = longest_period_s(chirp) * (1 + PERIOD_TOLERANCE)
    gaps = gaps[(gaps > shortest) & (gaps < longest)]
    if not len(gaps):
        raise _not_found()
    return float(np.median(gaps))


def _not_found() -> NoSweepError:
    return NoSweepError(
        "No matching sweep found. Check that RF is on and that the chirp settings match the synth."
    )


def _phase(crossings: _Crossings, period: float) -> float:
    """When in the period a frequency is crossed, from every crossing of it."""
    times = crossings.times_s
    return float(np.median(times - np.round((times - times[0]) / period) * period))


def _link(slices: list[_Slice], layout: Layout, chirp: Chirp, period: float) -> list[float]:
    """When a sweep starts in each capture, for as many slices as the sweep can be followed."""
    if not len(slices[0].upper.times_s):
        raise _not_found()
    # The start is where the line passes the start frequency. A reference error moves it by a few
    # microseconds at most.
    lead = (layout.boundaries_hz[0] - chirp.start_hz) / chirp.rate_hz_per_s
    starts = [_phase(slices[0].upper, period) - lead]
    for below, this in itertools.pairwise(slices):
        if not len(below.upper.times_s) or not len(this.lower.times_s):
            break
        into = _phase(below.upper, period) - starts[-1]
        starts.append(_phase(this.lower, period) - into)
    return [start % period for start in starts]


@dataclass(frozen=True, slots=True)
class _Grid:
    """The picture's columns, and how its rows are made."""

    low_hz: float
    column_hz: float
    period_s: float
    size: int  # samples in each spectrum
    points: int

    @property
    def spectra(self) -> int:
        """How many to take in a period: close enough for an even line, and two to a row."""
        apart = min(self.size / OVERLAPPING, self.period_s * RATE_HZ / ROWS / 2)
        return math.ceil(self.period_s * RATE_HZ / apart)


def _picture(
    cap: Capture, start: float, limits: tuple[float, float], grid: _Grid, count: int
) -> tuple[int, Floats]:
    """One slice's share of the picture: its first column, and the power in each cell."""
    freqs = cap.freq_hz + (np.arange(grid.points) - grid.points // 2) * RATE_HZ / grid.points
    used = (freqs >= limits[0]) & (freqs < limits[1])
    columns = np.floor((freqs[used] - grid.low_hz) / grid.column_hz).astype(int)
    window = np.hanning(grid.size + 2)[1:-1]
    into = (np.arange(grid.spectra) + 0.5) / grid.spectra * grid.period_s
    padded = np.pad(cap.iq, grid.size)
    power = np.zeros((grid.spectra, int(used.sum())))
    for number in range(count):
        first = np.round((start + number * grid.period_s + into) * RATE_HZ).astype(int)
        taken = padded[first[:, None] + grid.size - grid.size // 2 + np.arange(grid.size)]
        spectra = np.fft.fftshift(np.fft.fft(taken * window, grid.points), axes=1)
        power += np.abs(spectra[:, used]) ** 2
    power /= count * window.sum() ** 2
    # Keep the strongest in each cell, so that a fast sweep draws an unbroken line.
    across = np.flatnonzero(np.diff(columns, prepend=-1))
    down = np.ceil(np.arange(ROWS) * grid.spectra / ROWS).astype(int)
    cells = np.maximum.reduceat(np.maximum.reduceat(power, across, axis=1), down, axis=0)
    return int(columns[0]), cells


def stitch(
    captures: list[Capture], layout: Layout, chirp: Chirp, count: int = 1, detail: int = 1
) -> Stitched:
    """Put one sweep together.

    Args:
        captures: One for each slice of the layout, ``seconds_for`` long, at the same gain.
        layout: From ``plan``.
        chirp: What the synth was told to do.
        count: Sweeps to average, as far as the captures hold them.
        detail: How much finer than usual to resolve time. Finer blurs frequency.

    Returns:
        The picture. If the sweep stops short, what lies above is left empty.

    Raises:
        NoSweepError: If the first slice does not hold that chirp.
    """
    slices = _examine(captures, layout, chirp)
    period = _period(slices, chirp)
    starts = _link(slices, layout, chirp, period)
    used = slices[: len(starts)]
    rates = np.concatenate([c.rates_hz_per_s for s in used for c in (s.lower, s.upper)])
    rate = float(np.median(rates))
    if abs(rate / chirp.rate_hz_per_s - 1) > RATE_TOLERANCE:
        raise _not_found()
    followed = list(zip(captures, starts, strict=False))
    shortest = min((len(cap.iq) / RATE_HZ - start) / period for cap, start in followed)
    count = max(1, min(count, math.floor(shortest)))

    low, high = layout.centres_hz[0] - EDGE_HZ, layout.centres_hz[-1] + EDGE_HZ
    column = (high - low) / COLUMNS
    size = max(MIN_SMOOTHING, round(WINDOW_FACTOR * RATE_HZ / chirp.rate_hz_per_s**0.5 / detail))
    points = 1 << math.ceil(math.log2(max(size, 2 * RATE_HZ / column)))
    grid = _Grid(low, column, period, size, points)
    power = np.zeros((ROWS, COLUMNS))
    edges = (low, *layout.boundaries_hz, high)
    for (cap, start), limits in zip(followed, itertools.pairwise(edges), strict=False):
        first, cells = _picture(cap, start, limits, grid, count)
        part = power[:, first : first + cells.shape[1]]
        np.maximum(part, cells[:, : part.shape[1]], out=part)

    level_freqs, levels = _without_tilt(used, layout)
    return Stitched(
        start_hz=low + column / 2,
        step_hz=column,
        level_db=10 * np.log10(np.maximum(power, MIN_POWER)),
        period_s=period,
        rate_hz_per_s=rate,
        seen_to_hz=used[-1].top_hz,
        complete=len(starts) == len(captures),
        averaged=count,
        level_freqs_hz=level_freqs,
        levels_dbfs=levels,
    )
