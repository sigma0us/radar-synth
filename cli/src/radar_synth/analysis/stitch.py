"""Puts one sweep of a wide chirp together from captures of a part each. No hardware access.

The chirp repeats, but each capture begins at a moment of its own. Neighbouring slices overlap, so
the sweep crosses the boundary between them in both, and that crossing lines one up with the next.

Pauses vary by several microseconds from sweep to sweep, so the time from one boundary to the
next is always taken within one sweep. Just after a jump or a pause, a fast sweep has yet to settle
and may cross a boundary several times; while it recalibrates, the VCO also whips across the whole
band. Both slices see the same crossings then, and the time between them tells which is which.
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
MIN_CROSSING_SAMPLES = 4
FAR_S = 90e-6  # crossings further apart have nothing to do with each other; under any period
SAME_GAP_S = 4e-6
SAME_RATE = 0.15
MAX_CATCH_UP = 10  # times the sweep's rate; it was seen to catch up at 7
MISSING_COST, MIN_LIKENESS = 0.25, 0.5
UNSETTLED_S = 50e-6  # allowed for a fast sawtooth to get back on its line
MOSTLY = 0.6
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
    clean: NDArray[np.bool_]  # whether it was then on the line
    rates_hz_per_s: Floats

    def only(self, chosen: NDArray[np.bool_]) -> "_Crossings":
        """Some of them."""
        return _Crossings(self.times_s[chosen], self.clean[chosen], self.rates_hz_per_s[chosen])


@dataclass(frozen=True, slots=True)
class _Slice:
    """What one capture shows of the sweep."""

    lower: _Crossings  # at the boundary with the slice below
    upper: _Crossings
    top_hz: float
    level_freqs_hz: Floats
    levels_dbfs: Floats


NOTHING = _Crossings(np.zeros(0), np.zeros(0, bool), np.zeros(0))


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
    found: list[tuple[float, bool, float]] = []
    for first, end in itertools.batched(edges, 2, strict=True):
        above = freq[first:end] - at_hz
        rises = np.flatnonzero((above[:-1] < 0) & (above[1:] >= 0))
        if end - first < MIN_CROSSING_SAMPLES or not len(rises):
            continue
        if not _passes(above, int(rises[0])):
            continue
        moments = (np.arange(first, end) + 0.5) / RATE_HZ
        rate, time = _line(moments, above)
        if rate > MAX_CATCH_UP * chirp.rate_hz_per_s:
            continue  # the VCO, while it recalibrates
        clean = (abs((end - first) / due - 1) < DURATION_TOLERANCE
                 and abs(rate / chirp.rate_hz_per_s - 1) < RATE_TOLERANCE)
        if not clean:
            time = float(moments[rises[-1]])
        found.append((time, bool(clean), rate))
    times, kinds, rates = np.array(found).reshape(-1, 3).T
    return _Crossings(times, kinds.astype(bool), rates)


def _passes(above: Floats, first_rise: int) -> bool:
    """Whether it gets across. During a pause it may only hover about the boundary."""
    stays = above[-1] > 0 or np.mean(above[first_rise + 1 :] > 0) > MOSTLY
    return bool(above[0] < 0 and stays)


def _line(moments: Floats, above: Floats) -> tuple[float, float]:
    """The rate of a straight line through some points, and when it crosses zero."""
    middle = float(moments.mean())
    rate, there = (float(v) for v in np.polyfit(moments - middle, above, 1))
    return rate, middle - there / rate if rate else middle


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
    gaps = np.concatenate([np.diff(c.times_s[c.clean]) for s in slices for c in (s.lower, s.upper)])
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


def _window(chirp: Chirp) -> float:
    """The longest a sweep may take from one boundary to the next."""
    spare = MAX_PAUSE_S if chirp.recalibrate_hz else UNSETTLED_S
    return 2 * MAX_STEP_HZ / chirp.rate_hz_per_s + spare


def _likeness(one: _Crossings, other: _Crossings) -> Floats:
    """How much the crossings around each one of a list agree with those around each of another.

    Returns:
        One row for each of ``one``, one column for each of ``other``. A crossing at the same rate
        counts 1, and so does each neighbour at the same distance; each that the other lacks
        counts against it.
    """
    alike = np.zeros((len(one.times_s), len(other.times_s)))
    for row, here in enumerate(one.times_s):
        around = one.times_s - here
        around = around[(np.abs(around) < FAR_S) & (around != 0)]
        for column, there in enumerate(other.times_s):
            beside = other.times_s - there
            beside = beside[(np.abs(beside) < FAR_S) & (beside != 0)]
            shared = int((np.abs(around[:, None] - beside) < SAME_GAP_S).any(axis=1).sum())
            missing = max(len(around) + len(beside) - 2 * shared, 0)
            alike[row, column] = shared - MISSING_COST * missing
    rates = np.log(np.maximum(one.rates_hz_per_s, 1)[:, None] / np.maximum(other.rates_hz_per_s, 1))
    return alike + (np.abs(rates) < SAME_RATE)


def _alike(crossings: _Crossings, seen: _Crossings, places: NDArray[np.int_]) -> _Crossings:
    """The crossings most like those at some places in a list: one in each sweep at most."""
    if not len(crossings.times_s) or not len(places):
        return NOTHING
    best = _likeness(seen, crossings)[places].max(axis=0)
    times = crossings.times_s
    rivals = np.where(np.abs(times[:, None] - times) < FAR_S, best, -np.inf).max(axis=1)
    return crossings.only((best >= MIN_LIKENESS) & (best == rivals))


def _pairs(
    lower: _Crossings, upper: _Crossings, window: float
) -> tuple[NDArray[np.int_], NDArray[np.int_]]:
    """Match each lower crossing with the first upper one after it.

    Returns:
        The place of both in their lists. A lower crossing is left out if another comes before the
        upper one, or if that takes longer than the window.
    """
    after = np.searchsorted(upper.times_s, lower.times_s, side="right")
    places = np.arange(len(after))
    good = after < len(upper.times_s)
    good[:-1] &= after[:-1] != after[1:]
    places, after = places[good], after[good]
    near = upper.times_s[after] - lower.times_s[places] < window
    return places[near], after[near]


@dataclass(frozen=True, slots=True)
class _Boundary:
    """The same moment of each sweep, as the slices on both sides see it."""

    below: _Crossings
    above: _Crossings
    clean: bool


def _cleanest(below: _Crossings, above: _Crossings, enough: float) -> _Boundary:
    """The clean crossings, and any that are like them but not quite clean."""
    if min(below.clean.sum(), above.clean.sum()) < enough:
        return _Boundary(NOTHING, NOTHING, clean=False)
    like = _matched(below, above, above, np.flatnonzero(above.clean))
    usual = float(np.median(above.rates_hz_per_s[above.clean]))
    one, other = (
        whole.only(whole.clean | np.isin(whole.times_s, some.times_s)
                   & (np.abs(whole.rates_hz_per_s / usual - 1) < SAME_RATE))
        for whole, some in ((below, like.below), (above, like.above)))
    return _Boundary(one, other, clean=True)


def _follow(slices: list[_Slice], boundaries: list[_Boundary], known: int, window: float) -> None:
    """Find one crossing in each sweep where none is clean, working outwards from one that is."""
    for number in range(known - 1, -1, -1):
        if not boundaries[number].clean:
            below, above = slices[number].upper, slices[number + 1].lower
            places, _ = _pairs(above, boundaries[number + 1].below, window)
            boundaries[number] = _matched(below, above, above, places)
    for number in range(known + 1, len(boundaries)):
        if not boundaries[number].clean:
            below, above = slices[number].upper, slices[number + 1].lower
            _, places = _pairs(boundaries[number - 1].above, below, window)
            boundaries[number] = _matched(below, above, below, places)


def _matched(
    below: _Crossings, above: _Crossings, seen: _Crossings, places: NDArray[np.int_]
) -> _Boundary:
    """Pick the crossings that are like those at some places in the list of either slice."""
    return _Boundary(_alike(below, seen, places), _alike(above, seen, places), clean=False)


def _starts(
    slices: list[_Slice], layout: Layout, chirp: Chirp, period: float, length: float
) -> list[list[float]]:
    """When whole sweeps start in each capture, for as many slices as the sweep can be followed."""
    enough = max(1.0, MOSTLY * math.floor(length / period))
    boundaries = [_cleanest(a.upper, b.lower, enough) for a, b in itertools.pairwise(slices)]
    known = next((n for n, boundary in enumerate(boundaries) if boundary.clean), None)
    if known is None:
        raise _not_found()
    _follow(slices, boundaries, known, _window(chirp))
    passed, seen = _passages(boundaries, known, _window(chirp))
    # The start is where the line passes the start frequency, so it is counted back from the clean
    # crossing. A pause before that is of unknown length, so count from the first boundary then,
    # which the sweep may reach a few microseconds off its line.
    paused = layout.boundaries_hz[known] > chirp.start_hz + (chirp.recalibrate_hz or math.inf)
    at = 0 if paused else known
    start = passed[at] - (layout.boundaries_hz[at] - chirp.start_hz) / chirp.rate_hz_per_s
    every = []
    for number in range(len(seen)):
        starts = seen[number] + start
        whole = starts[(starts >= 0) & (starts + period <= length)]
        if not len(whole):
            break
        every.append([float(time) for time in whole])
    return every


def _passages(
    boundaries: list[_Boundary], known: int, window: float
) -> tuple[dict[int, float], dict[int, Floats]]:
    """Put the boundaries on one time scale, which is 0 at the known one.

    Returns:
        When the sweep passes each boundary, and by slice, when that 0 falls in its capture: once
        for each sweep.

    Raises:
        NoSweepError: If the sweep cannot be followed down to the first slice.
    """
    passed, seen = {known: 0.0}, {}
    for number in [*range(known, 0, -1), *range(known + 1, len(boundaries))]:
        lower, upper = boundaries[number - 1].above, boundaries[number].below
        first, second = _pairs(lower, upper, window)
        if not len(first):
            if number <= known:
                raise _not_found()
            break
        gaps = upper.times_s[second] - lower.times_s[first]
        gap = float(np.sort(gaps)[len(gaps) // 2])  # one that a sweep really took
        if number <= known:
            passed[number - 1] = passed[number] - gap
        else:
            passed[number] = passed[number - 1] + gap
        usual = np.argsort(np.abs(gaps - gap), kind="stable")  # the best sweeps first
        seen[number] = lower.times_s[first][usual] - passed[number - 1]
    seen[0] = boundaries[0].below.times_s - passed[0]
    last = max(passed) + 1
    if last not in seen:
        seen[last] = boundaries[last - 1].above.times_s - passed[last - 1]
    return passed, seen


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
    cap: Capture, starts: list[float], limits: tuple[float, float], grid: _Grid
) -> tuple[int, Floats]:
    """One slice's share of the picture: its first column, and the power in each cell."""
    freqs = cap.freq_hz + (np.arange(grid.points) - grid.points // 2) * RATE_HZ / grid.points
    used = (freqs >= limits[0]) & (freqs < limits[1])
    columns = np.floor((freqs[used] - grid.low_hz) / grid.column_hz).astype(int)
    window = np.hanning(grid.size + 2)[1:-1]
    into = (np.arange(grid.spectra) + 0.5) / grid.spectra * grid.period_s
    padded = np.pad(cap.iq, grid.size)
    power = np.zeros((grid.spectra, int(used.sum())))
    for start in starts:
        first = np.round((start + into) * RATE_HZ).astype(int)
        taken = padded[first[:, None] + grid.size - grid.size // 2 + np.arange(grid.size)]
        spectra = np.fft.fftshift(np.fft.fft(taken * window, grid.points), axes=1)
        power += np.abs(spectra[:, used]) ** 2
    power /= len(starts) * window.sum() ** 2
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
    length = min(len(cap.iq) for cap in captures) / RATE_HZ
    starts = _starts(slices, layout, chirp, period, length)
    if not starts:
        raise _not_found()
    used = slices[: len(starts)]
    rates = np.concatenate([c.rates_hz_per_s[c.clean] for s in used for c in (s.lower, s.upper)])
    rate = float(np.median(rates))
    if abs(rate / chirp.rate_hz_per_s - 1) > RATE_TOLERANCE:
        raise _not_found()
    count = min(count, *(len(some) for some in starts))

    low, high = layout.centres_hz[0] - EDGE_HZ, layout.centres_hz[-1] + EDGE_HZ
    column = (high - low) / COLUMNS
    size = max(MIN_SMOOTHING, round(WINDOW_FACTOR * RATE_HZ / chirp.rate_hz_per_s**0.5 / detail))
    points = 1 << math.ceil(math.log2(max(size, 2 * RATE_HZ / column)))
    grid = _Grid(low, column, period, size, points)
    power = np.zeros((ROWS, COLUMNS))
    edges = (low, *layout.boundaries_hz, high)
    for cap, some, limits in zip(captures, starts, itertools.pairwise(edges), strict=False):
        first, cells = _picture(cap, some[:count], limits, grid)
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
